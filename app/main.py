
from typing import List, Optional, Annotated

from fastapi import FastAPI, Request, Form, HTTPException, Query
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded
from pydantic import BaseModel, Field
import os
from pathlib import Path
import re
import uuid
from .security import login, logout, get_current_user, require_login
from . import network, lvm, shares, san, ha, forgotpassword
import time
import datetime
import asyncio
import configparser
import logging
import collections
import pydantic
import json
from .gspsutil import GSPSUtil
from .usermgr import UserManager
from .licenseclass import License, Options
from .hash_passwords import HashPasswords
from .returnvalue import ReturnValue, ErrorCodes

REDIRECT_DELAY_SECONDS = 5
def _default_monit_config_path() -> Path:
    env_path = os.getenv("MONIT_CONFIG_PATH")
    if env_path:
        return Path(env_path)

    is_root = hasattr(os, "geteuid") and os.geteuid() == 0
    if is_root:
        return Path("/etc/monit/monitrc")

    return Path.home() / ".san-nas" / "monit" / "monitrc"
MONIT_BLOCK_START = "# BEGIN SAN-NAS MONIT SETTINGS"
MONIT_BLOCK_END = "# END SAN-NAS MONIT SETTINGS"
MONIT_DEFAULT_INTERVAL = 60
MONIT_DEFAULT_CPU = 85
MONIT_DEFAULT_MEMORY = 90
MONIT_DEFAULT_DISK = 90
MONIT_DEFAULT_SMTP_PORT = 587
MONIT_DEFAULT_TLS = "tlsv12"

def _operation_response(request: Request, redirect_url: str, success: bool, message: str, status_code: int) -> HTMLResponse:
    """Return a templated response that redirects back to ``redirect_url``."""

    normalized_message = message.strip() if message else ""
    if not normalized_message:
        normalized_message = "Operation completed successfully." if success else "Operation failed."

    context = {
        "request": request,
        "success": success,
        "message": normalized_message,
        "redirect_url": redirect_url,
        "delay": REDIRECT_DELAY_SECONDS,
    }
    return templates.TemplateResponse("operation_result.html", context, status_code=status_code)


def _tuple_operation_response(request: Request, redirect_url: str, rc: int, out: str, err: str, success_message: str = "", failure_message: str = "") -> HTMLResponse:
    """Render a response for operations that return ``(rc, stdout, stderr)``."""

    if rc == 0:
        message = out or success_message
        return _operation_response(request, redirect_url, True, message, 200)

    message = err or out or failure_message
    return _operation_response(request, redirect_url, False, message, 400)

app = FastAPI(title="SAN/NAS Manager (Rocky 9)")

app.mount("/static", StaticFiles(directory="app/static"), name="static")
templates = Jinja2Templates(directory="app/templates")
limiter = Limiter(key_func=get_remote_address)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# Logger setup
logger = logging.getLogger("san-nas-manager")

# Initialize GSPSUtil instance - used across multiple endpoints to gather system stats
GSPSUtil_instance = GSPSUtil()
class ioData(pydantic.BaseModel):
    time: str
    read_iops: float
    write_iops: float
    read_throughput: float
    write_throughput: float
    num_entries: int
    
io_history = collections.deque(maxlen=60) # Store last 60 entries (last 8 hours if collected every 8 minutes)
performance_history = collections.deque(maxlen=60) # Store last 60 entries (1 hour if collected every minute)

class cpuData(pydantic.BaseModel):
    time: str
    user: float
    system: float
    iowait_idle: float

cpu_history = collections.deque(maxlen=60) # Store last 60 entries (1 hour if collected every minute)

users = UserManager() # Simple user manager implemented as a JSON dictionary
superuser = "superadmin"
config = configparser.ConfigParser()
config.read('./app/config.ini')
if 'Users' in config:
    superuser = config.get('Users', 'superuser_username', fallback=superuser).lower()
    failed_attempts = config.getint('Users', 'failed_attempts_limit', fallback=5)
    lockout_duration_minutes = config.getint('Users', 'lockout_duration_minutes', fallback=15) * 60
limiter_string = f"{failed_attempts}/minute"
logging.info(f"superuser = {superuser}, limiter_string = {limiter_string}, lockout_duration = {lockout_duration_minutes} seconds")

# In-memory cache to track locked accounts based on failed login attempts
# { username: {'attempts': 0, 'lockout_until': timestamp} }
locked_users_cache = {}

def authenticate_user(username, password):
    now = time.time()
    message = ""
    # Check if user is currently locked out
    if username in locked_users_cache:
        user_data = locked_users_cache[username]
        if user_data['lockout_until'] and now < user_data['lockout_until']:
            remaining = int(user_data['lockout_until'] - now)
            message = f"Account locked. Try again in {remaining // 60} minutes."
            return False, message
        # Lockout expired, reset if needed
        if user_data['lockout_until'] and now >= user_data['lockout_until']:
            user_data['attempts'] = 0
            user_data['lockout_until'] = None

    if users.verify_user(username, password):
        # Successful login, reset attempts
        if username in locked_users_cache:
            locked_users_cache[username]['attempts'] = 0
            locked_users_cache[username]['lockout_until'] = None
        return True, "Login successful."
    else:
        # Failed login, increment attempts
        if username not in locked_users_cache:
            locked_users_cache[username] = {'attempts': 1, 'lockout_until': None}
        else:
            locked_users_cache[username]['attempts'] += 1

        # Check if attempts exceed limit
        if locked_users_cache[username]['attempts'] >= failed_attempts:
            locked_users_cache[username]['lockout_until'] = now + lockout_duration_minutes
            message = f"Account locked due to too many failed attempts. Try again in {lockout_duration_minutes // 60} minutes."
        else:
            remaining_attempts = failed_attempts - locked_users_cache[username]['attempts']
            message = f"Invalid credentials. {remaining_attempts} attempt(s) remaining before lockout."
        return False, message
    
def get_disk_data(history_type: int):
    # get Input, output operations per second from gspsutil
    num_entries = len(io_history)
    read_iops, write_iops = GSPSUtil_instance.get_iop_persecond()
    read_throughput, write_throughput, total_throughput = GSPSUtil_instance.get_disk_throughput()
    current_time = time.time()
    if num_entries < 8 and history_type == 1:
        formatted_time = time.strftime("%H:%M:%S", time.localtime(current_time))
    else:
        formatted_time = time.strftime("%H:%M", time.localtime(current_time))
    if history_type == 2:
        performance_history.append(ioData(
            time=formatted_time,
            read_iops=read_iops,
            write_iops=write_iops,
            read_throughput=read_throughput,
            write_throughput=write_throughput,
            num_entries=num_entries
        ))
        return list(performance_history)
    else:
        io_history.append(ioData(
            time=formatted_time,
            read_iops=read_iops,
            write_iops=write_iops,
            read_throughput=read_throughput,
            write_throughput=write_throughput,
            num_entries=num_entries
        ))
        return list(io_history)

def get_cpu_usage_data():
    # get CPU usage data
    user_usage, system_usage, iowait_idle = GSPSUtil_instance.get_cpu_usage(interval=1)
    logger.debug(f"Fetched CPU usage - User: {user_usage}, System: {system_usage}, IOWait/Idle: {iowait_idle}")
    current_time = time.time()
    formatted_time = time.strftime("%H:%M", time.localtime(current_time))
    cpu_history.append(cpuData(
        time=formatted_time,
        user=user_usage,
        system=system_usage,
        iowait_idle=iowait_idle
    ))
    return list(cpu_history)
 
async def journal_generator():
    process = await asyncio.create_subprocess_exec(
        "/usr/bin/journalctl",
        "-f",
        "-o",
        "short-iso",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    try:
        while True:
            line = await process.stdout.readline()
            if not line:
                await asyncio.sleep(0.2)
                continue
            decoded = line.decode("utf-8", errors="replace").rstrip()
            yield f"data: {decoded}\n\n"
    finally:
        if process.returncode is None:
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), timeout=2)
            except asyncio.TimeoutError:
                process.kill()
 

class MonitSettings(BaseModel):
    enabled: bool = True
    alert_email: Optional[str] = None
    smtp_server: Optional[str] = None
    smtp_port: Optional[int] = Field(default=None, ge=1, le=65535)
    smtp_username: Optional[str] = None
    smtp_password: Optional[str] = None
    smtp_tls: Optional[str] = Field(default=None, pattern="^(tlsv12|tlsv13|none)$")
    interval: Optional[int] = Field(default=None, ge=10)
    cpu: Optional[int] = Field(default=None, ge=1, le=100)
    memory: Optional[int] = Field(default=None, ge=1, le=100)
    disk: Optional[int] = Field(default=None, ge=1, le=100)
    notes: Optional[str] = None


def _normalize_monit_settings(settings: MonitSettings) -> MonitSettings:
    return MonitSettings(
        enabled=settings.enabled,
        alert_email=(settings.alert_email or "").strip() or None,
        smtp_server=(settings.smtp_server or "").strip() or None,
        smtp_port=settings.smtp_port or MONIT_DEFAULT_SMTP_PORT,
        smtp_username=(settings.smtp_username or "").strip() or None,
        smtp_password=(settings.smtp_password or "").strip() or None,
        smtp_tls=(settings.smtp_tls or MONIT_DEFAULT_TLS),
        interval=settings.interval or MONIT_DEFAULT_INTERVAL,
        cpu=settings.cpu or MONIT_DEFAULT_CPU,
        memory=settings.memory or MONIT_DEFAULT_MEMORY,
        disk=settings.disk or MONIT_DEFAULT_DISK,
        notes=(settings.notes or "").strip() or None,
    )


def _render_monit_config(settings: MonitSettings) -> str:
    lines = [
        MONIT_BLOCK_START,
        "set logfile syslog",
        f"set daemon {settings.interval if settings.enabled else 0}",
    ]

    if settings.enabled and settings.smtp_server:
        mailserver_line = f"set mailserver {settings.smtp_server} port {settings.smtp_port}"
        if settings.smtp_username:
            mailserver_line += f' username "{settings.smtp_username}"'
        if settings.smtp_password:
            mailserver_line += f' password "{settings.smtp_password}"'
        if settings.smtp_tls and settings.smtp_tls != "none":
            mailserver_line += f" using {settings.smtp_tls.upper()}"
        lines.append(mailserver_line)

    if settings.enabled and settings.alert_email:
        lines.append(f"set alert {settings.alert_email}")

    if settings.notes:
        lines.append(f"# Notes: {settings.notes}")

    lines.extend(
        [
            "check system $HOST",
            f"  if cpu usage > {settings.cpu}% for 2 cycles then alert",
            f"  if memory usage > {settings.memory}% for 2 cycles then alert",
            f"  if filesystem / usage > {settings.disk}% then alert",
            MONIT_BLOCK_END,
        ]
    )
    return "\n".join(lines) + "\n"

def _write_monit_config(path: Path, block: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        existing = path.read_text(encoding="utf-8")
        if MONIT_BLOCK_START in existing and MONIT_BLOCK_END in existing:
            pattern = re.compile(
                rf"{re.escape(MONIT_BLOCK_START)}.*?{re.escape(MONIT_BLOCK_END)}",
                re.DOTALL,
            )
            updated = pattern.sub(block.strip("\n"), existing)
            content = updated if updated.endswith("\n") else f"{updated}\n"
        else:
            content = existing.rstrip() + "\n\n" + block
    else:
        content = block
    path.write_text(content, encoding="utf-8")
    os.chmod(path, 0o600)
    
# --- Auth ---
@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    user = get_current_user(request)
    if not user:
        return RedirectResponse("/login", status_code=307)
    sizes = GSPSUtil_instance.get_lsblk()
    total_size = sum([s['size'] for s in sizes if s['type'] == 'disk'])
    sizes.append({'name': 'Total GigaBytes', 'size': total_size, 'type': 'total'})
    partitions = GSPSUtil_instance.get_disk_partition_usages()

    mountpoints = []
    mountpoints.append("/")
    for partition in partitions:
         mnt = partition.mountpoint
         if mnt.startswith("/mnt/") or mnt.startswith("/media/"):
            mountpoints.append(mnt)
    return templates.TemplateResponse("home.html", {"request": request, "user": user, "mountpoints": mountpoints, "sizes": sizes})

@app.get("/login", response_class=HTMLResponse)
def login_form(request: Request):
    return templates.TemplateResponse("login.html", {"request": request})

@app.post("/login")
@limiter.limit(limiter_string) # Limit to n(from config.ini) login attempts per minute per IP    
def do_login(username: str=Form(...), password: str=Form(...), request: Request=None):
    username = username.lower()
    logging.info(f"Attempting login for user: {username}")
    
    is_valid, message = authenticate_user(username, password)
    if is_valid:
        sid = str(uuid.uuid4())
        login(username, sid)
        resp = RedirectResponse("/", status_code=302)
        resp.set_cookie("sid", sid, httponly=True, samesite="lax")
        return resp
    else:
        return HTMLResponse(content=f"<h3>{message}</h3>", status_code=401)

@app.get("/logout")
def do_logout(request: Request):
    sid = request.cookies.get("sid","")
    logout(sid)
    resp = RedirectResponse("/login", status_code=302)
    resp.delete_cookie("sid")
    return resp
    
@app.get("/register", response_class=HTMLResponse)
def register_form(request: Request):
    return templates.TemplateResponse("register.html", {"request": request})

@app.post("/doregister")
def do_register(admin_password: str=Form(...), username: str=Form(...), email: str=Form(...), password: str=Form(...)):
    username = username.lower()
    logging.info(f"Attempting to register user: {username}")
    # validate admin password
    if users.verify_user(superuser, admin_password):
        logging.info(f"Admin password verified for user registration by superuser: {superuser}")
        try:
            users.add_user(username, email, password)
            return RedirectResponse(url="/login", status_code=302)
        except ValueError as e:
            return HTMLResponse(content=f"<h3>{str(e)}</h3>", status_code=400)
    else:
        logging.info(f"Entered invalid admin password")
        return HTMLResponse(content=f"<h3>Unauthorized</h3>", status_code=401)

    
@app.get("/forgot-password", response_class=HTMLResponse)
def forgot_password_form(request: Request):
    return templates.TemplateResponse("askforgotpassword.html", {"request": request})

@app.post("/do-forgot-password")
async def do_forgot_password(request: Request, username: str=Form(...)):
    # Implementation for handling forgot password logic
    username = username.lower()
    logging.info(f"Received forgot password request for user: {username}")
    userlist = users.list_users()
    if username in userlist:
        user_email = users.get_user_email(username)
        url = request.url_for("reset_forgot_password")
        await forgotpassword.send_password_reset_email(username, user_email, url)

    # Return a generic success message in all cases to prevent enumeration
    return JSONResponse(
        status_code=200,
        content={"message": "If this username is associated with an account, a password reset email has been sent."}
    )

@app.get("/reset_forgot_password", response_class=HTMLResponse, name="reset_forgot_password")
def displayresetforgotpasswordform(request: Request, token: str=Query(...)):
    # Implementation for rendering the password reset form
    logging.info(f"Received request to reset password token: {token}")
    username = forgotpassword.verifyjwt(token)
    if username is not None:
        users.update_jwt_token(username, None)  # Invalidate the token after successful verification
        return templates.TemplateResponse("resetforgotpassword.html", {"request": request, "username": username})
    else:   
        logging.error(f"Error occurred while verifying JWT: Invalid or expired reset password link")
        return HTMLResponse(content="<h3>Invalid or expired link</h3>", status_code=400)

@app.post("/do_reset_forgot_password")
def doresetforgotpassword(request: Request, username: str=Form(...), new_password: str=Form(...)):
    logging.info(f"Post request to reset password for user: {username}, new_password length: {len(new_password)}")

    try:
        users.update_password(username, new_password)
        logging.info(f"Password reset successful for user: {username}")
        return HTMLResponse(content="<h3>Password reset successful</h3><br><h4>Please close this window</h4>", status_code=200)
    except Exception as e:
        logging.error(f"Error occurred while resetting password for user {username}: {str(e)}")
        return HTMLResponse(content=f"<h3>Error resetting password: {str(e)}</h3>", status_code=500)    
 
@app.get("/users", response_class=HTMLResponse)
def users_list(request: Request):
    user = get_current_user(request)
    if not user:
        return RedirectResponse("/login", status_code=307)
    
    logging.info(f'user = {user} superuser = {superuser}')
    if user == superuser:
        userlist = UserManager().list_users() # Create a new instance to load the latest user data
        sorted_users = dict(sorted(userlist.items()))
        return templates.TemplateResponse("users.html", {"request": request, "username": user, "superuser": superuser, "users": sorted_users})
    else:
        email = users.get_user_email(user)
        return templates.TemplateResponse("edituser.html", {"request": request, "username": user, "edit_email": email})  

@app.get("/edit_user", response_class=HTMLResponse)
def edit_user_form(request: Request):
    user = get_current_user(request)
    if not user:
        return RedirectResponse("/login", status_code=307)

    if user != superuser:
        return HTMLResponse(content="<h3>Unauthorized</h3>", status_code=403)
    
    email = users.get_user_email(user)
    logging.info(f"Editing user: {user} with email: {email}")
    return templates.TemplateResponse("edituser.html", {"request": request, "username": user, "edit_email": email})

@app.get("/super_edit_user", response_class=HTMLResponse)
def superedituser(request: Request, username: str=Query(...)):
    user = get_current_user(request)
    if not user:
        return RedirectResponse("/login", status_code=307)

    if user != superuser:
        return HTMLResponse(content="<h3>Unauthorized</h3>", status_code=403)
    
    email = users.get_user_email(username)
    logger.info(f"Editing user: {username} with email: {email}")
    return templates.TemplateResponse("editsuperuser.html", {"request": request, "username": username, "edit_email": email})

@app.get("/delete_user", response_class=HTMLResponse)
def delete_user(request: Request, username: str=Query(...)):
    user = get_current_user(request)
    logging.info(f"Received delete user request for: {username} by user: {user}")
    if not user:
        return RedirectResponse("/login", status_code=307)

    if user != superuser:
        return HTMLResponse(content="<h3>Unauthorized</h3>", status_code=403)
    
    try:
        users.delete_user(username)
        resp = RedirectResponse(url="/users", status_code=302)
        return resp
    except ValueError as e:
        return HTMLResponse(content=f"<h3>{str(e)}</h3>", status_code=400)

@app.post("/doedit_user")
def do_edit_user(request: Request, email_address: str=Form(...), current_password: Optional[str]=Form(None), new_password: Optional[str]=Form(None), confirm_password: Optional[str]=Form(None)):
    isChangedPwd = (current_password is not None) and (new_password is not None) and (confirm_password is not None)
    user = get_current_user(request)
    if not user:
        return RedirectResponse("/login", status_code=307)
    
    # check if need to update the password.
    if isChangedPwd:
        if users.verify_user(user, current_password):
        # update both email and password
            try:
                users.update_user(user, email_address, new_password)
                logout(request.cookies.get("sid",""))
                resp = RedirectResponse("/login", status_code=302)
                resp.delete_cookie("sid")
                return resp
            except Exception as e:
                return HTMLResponse(content=f"<h3>Error updating password: {str(e)}</h3>", status_code=500)
        else:
            return HTMLResponse(content=f"<h3>Current password is incorrect.</h3>", status_code=400)
    else:
        # update email only, no need to logout
        try:
            users.update_user_email(user, email_address)
            return RedirectResponse("/", status_code=302)
        except Exception as e:
            return HTMLResponse(content=f"<h3>Error updating email: {str(e)}</h3>", status_code=500)

@app.post("/doeditsuperuser")
def do_edit_super_user(request: Request, username: str=Form(...), user_email: Optional[str]=Form(...), admin_password: Optional[str]=Form(None), new_password: Optional[str]=Form(None)):
    user = get_current_user(request)
    if not user:
        return RedirectResponse("/login", status_code=307)

    if user != superuser:
        return HTMLResponse(content="<h3>Unauthorized</h3>", status_code=403)

    isChangedPwd = (admin_password is not None) and (new_password is not None)
    logger.info(f"Received edit request for user: {username} by superuser: {user}, isChangedPwd: {isChangedPwd}")
    try:
        if isChangedPwd:
            if users.verify_user(user, admin_password):
                users.update_user(username, user_email, new_password)
                return RedirectResponse("/users", status_code=302)
            else:
                return HTMLResponse(content=f"<h3>Admin password is incorrect.</h3>", status_code=400)
        else:
            users.update_user_email(username, user_email)
        return RedirectResponse("/users", status_code=302)
    except Exception as e:
        return HTMLResponse(content=f"<h3>Error updating user: {str(e)}</h3>", status_code=500)
# --- Network ---
@app.get("/network", response_class=HTMLResponse)
def network_page(request: Request):
    user = get_current_user(request)
    if not user: return RedirectResponse("/login", 307)
    data = network.network_page()
    context = {"request": request, "user": user, **data}
    return templates.TemplateResponse("network.html", context)

@app.post("/network/static")
def network_static(
    request: Request,
    connection: str = Form(...),
    ip: str = Form(...),
    gw: str = Form(""),
    dns: str = Form(""),
    disable_default_route: bool = Form(False),
):
    try:
        result = network.set_static(connection, ip, gw or None, dns or None, disable_default_route)
    except Exception as exc:  # pragma: no cover - runtime errors bubble to UI
        return _operation_response(request, "/network", False, str(exc), 400)

    conn_name = result.get("connection", connection)
    message = f"Static network configuration applied to {conn_name}."
    return _operation_response(request, "/network", True, message, 200)

@app.post("/network/dhcp")
def network_dhcp(
    request: Request,
    connection: str = Form(...),
    disable_default_route: bool = Form(False),
):
    try:
        result = network.set_dhcp(connection, disable_default_route)
    except Exception as exc:  # pragma: no cover - runtime errors bubble to UI
        return _operation_response(request, "/network", False, str(exc), 400)

    conn_name = result.get("connection", connection)
    message = f"DHCP enabled on {conn_name}."
    return _operation_response(request, "/network", True, message, 200)

@app.post("/network/floating-ip")
def network_floating_ip(
    request: Request,
    name: str = Form(...),
    ip: str = Form(...),
    netmask: str = Form(...),
):
    pcs_params = f"ip={ip} cidr_netmask={netmask} op monitor interval=30s"
    rc, out, err = ha.pcs_resource_create(name, "ocf:heartbeat:IPaddr2", pcs_params)
    return _tuple_operation_response(
        request,
        "/network",
        rc,
        out,
        err,
        success_message=f"Floating IP resource {name} created.",
        failure_message=f"Failed to create floating IP resource {name}.",
    )

# --- LVM ---
@app.get("/lvm", response_class=HTMLResponse)
def lvm_page(request: Request):
    user = get_current_user(request)
    if not user: return RedirectResponse("/login", 307)
    data = lvm.lvm_page()
    context = {
        "request": request,
        "user": user,
        "pvs": data.get("pvs"),
        "vgs": data.get("vgs"),
        "lvs": data.get("lvs"),
        "errors": data.get("errors", {}),
        "choices": data.get("choices", {}),
    }
    return templates.TemplateResponse("lvm.html", context)

@app.post("/lvm/pvcreate")
def do_pvcreate(request: Request, dev: str=Form(...)):
    rc, out, err = lvm.do_pvcreate(dev)
    return _tuple_operation_response(
        request,
        "/lvm",
        rc,
        out,
        err,
        success_message=f"Physical volume created on {dev}.",
        failure_message=f"Failed to create physical volume on {dev}.",
    )


@app.post("/lvm/pvremove")
def do_pvremove(request: Request, dev: str=Form(...)):
    rc, out, err = lvm.do_pvremove(dev)
    return _tuple_operation_response(
        request,
        "/lvm",
        rc,
        out,
        err,
        success_message=f"Physical volume {dev} deleted.",
        failure_message=f"Failed to delete physical volume {dev}.",
    )

@app.post("/lvm/vgcreate")
def do_vgcreate(request: Request, name: str=Form(...), devs: List[str]=Form(...)):
    rc, out, err = lvm.do_vgcreate(name, devs)
    if rc != 0:
        return _tuple_operation_response(
            request,
            "/lvm",
            rc,
            out,
            err,
            success_message=f"Volume group {name} created.",
            failure_message=f"Failed to create volume group {name}.",
        )

    pcs_params = f"volgrpname={name} exclusive=true"
    pcs_rc, pcs_out, pcs_err = ha.pcs_resource_create(
        name,
        "ocf:heartbeat:LVM-activate",
        pcs_params,
    )
    if pcs_rc != 0:
        pcs_message = pcs_err or pcs_out or "Failed to create PCS resource."
        message = f"Volume group {name} created, but PCS resource creation failed: {pcs_message}"
        return _operation_response(request, "/lvm", False, message, 400)

    group_rc, group_out, group_err = ha.pcs_resource_group_add(f"{name}-group", name)
    if group_rc != 0:
        group_message = group_err or group_out or "Failed to add PCS resource to group."
        message = f"Volume group {name} created, but PCS grouping failed: {group_message}"
        return _operation_response(request, "/lvm", False, message, 400)

    message = f"Volume group {name} created and PCS resource configured."
    return _operation_response(request, "/lvm", True, message, 200)

@app.post("/lvm/vgextend")
def do_vgextend(request: Request, name: str=Form(...), dev: str=Form(...)):
    rc, out, err = lvm.do_vgextend(name, dev)
    return _tuple_operation_response(
        request,
        "/lvm",
        rc,
        out,
        err,
        success_message=f"Volume group {name} extended with {dev}.",
        failure_message=f"Failed to extend volume group {name} with {dev}.",
    )


@app.post("/lvm/vgremove")
def do_vgremove(request: Request, name: str=Form(...)):
    rc, out, err = lvm.do_vgremove(name)
    return _tuple_operation_response(
        request,
        "/lvm",
        rc,
        out,
        err,
        success_message=f"Volume group {name} deleted.",
        failure_message=f"Failed to delete volume group {name}.",
    )

@app.post("/lvm/lvcreate")
def do_lvcreate(request: Request, vg: str=Form(...), name: str=Form(...), size: str=Form(...)):
    rc, out, err = lvm.do_lvcreate(vg, name, size)
    return _tuple_operation_response(
        request,
        "/lvm",
        rc,
        out,
        err,
        success_message=f"Logical volume {name} created in {vg}.",
        failure_message=f"Failed to create logical volume {name} in {vg}.",
    )

@app.post("/lvm/lvextend")
def do_lvextend(request: Request, lvpath: str=Form(...), size: str=Form(...)):
    rc, out, err = lvm.do_lvextend(lvpath, size)
    return _tuple_operation_response(
        request,
        "/lvm",
        rc,
        out,
        err,
        success_message=f"Logical volume {lvpath} extended.",
        failure_message=f"Failed to extend logical volume {lvpath}.",
    )


@app.post("/lvm/lvremove")
def do_lvremove(request: Request, lvpath: str=Form(...)):
    rc, out, err = lvm.do_lvremove(lvpath)
    return _tuple_operation_response(
        request,
        "/lvm",
        rc,
        out,
        err,
        success_message=f"Logical volume {lvpath} deleted.",
        failure_message=f"Failed to delete logical volume {lvpath}.",
    )


@app.post("/lvm/lvumount")
def do_lvumount(request: Request, lvpath: str=Form(...)):
    rc, out, err = lvm.do_lvumount(lvpath)
    return _tuple_operation_response(
        request,
        "/lvm",
        rc,
        out,
        err,
        success_message=f"Logical volume {lvpath} unmounted.",
        failure_message=f"Failed to unmount logical volume {lvpath}.",
    )


@app.post("/lvm/lvwipe")
def do_lvwipe(request: Request, lvpath: str=Form(...)):
    rc, out, err = lvm.do_lvwipe(lvpath)
    return _tuple_operation_response(
        request,
        "/lvm",
        rc,
        out,
        err,
        success_message=f"Logical volume {lvpath} wiped.",
        failure_message=f"Failed to wipe logical volume {lvpath}.",
    )


@app.post("/lvm/snapshot")
def do_snapshot(request: Request, lvpath: str=Form(...), snap_name: str=Form(...), size: str=Form(...)):
    rc, out, err = lvm.do_snapshot(lvpath, snap_name, size)
    return _tuple_operation_response(
        request,
        "/lvm",
        rc,
        out,
        err,
        success_message=f"Snapshot {snap_name} created for {lvpath}.",
        failure_message=f"Failed to create snapshot {snap_name} for {lvpath}.",
    )

@app.post("/lvm/snapshot-schedule")
def do_snapshot_schedule(
    request: Request,
    lvpath: str = Form(...),
    origin: str = Form(...),
    size: str = Form(...),
    interval_value: str = Form(...),
    interval_unit: str = Form(...),
):
    rc, out, err = lvm.do_snapshot_schedule(lvpath, origin, size, interval_value, interval_unit)
    return _tuple_operation_response(
        request,
        "/lvm",
        rc,
        out,
        err,
        success_message=out or f"Snapshot refresh scheduled for {lvpath}.",
        failure_message=err or f"Failed to schedule snapshot refresh for {lvpath}.",
    )


@app.post("/lvm/snapshot-unschedule")
def do_snapshot_unschedule(request: Request, lvpath: str = Form(...)):
    rc, out, err = lvm.do_snapshot_unschedule(lvpath)
    return _tuple_operation_response(
        request,
        "/lvm",
        rc,
        out,
        err,
        success_message=out or f"Snapshot refresh schedule removed for {lvpath}.",
        failure_message=err or f"Failed to remove snapshot refresh schedule for {lvpath}.",
    )

@app.post("/fs/mkfs")
def do_mkfs(request: Request, fs: str=Form(...), dev: str=Form(...), opts: str=Form("")):
    rc, out, err = lvm.do_mkfs(fs, dev, opts)
    return _tuple_operation_response(
        request,
        "/lvm",
        rc,
        out,
        err,
        success_message=f"Filesystem {fs} created on {dev}.",
        failure_message=f"Failed to create filesystem {fs} on {dev}.",
    )

@app.post("/fs/mount")
def do_mount(request: Request, dev: str=Form(...), mnt: str=Form(...), fs: str=Form(...), opts: str=Form("defaults")):
    rc, out, err = lvm.do_mount(dev, mnt, fs, opts)
    return _tuple_operation_response(
        request,
        "/lvm",
        rc,
        out,
        err,
        success_message=f"{dev} mounted at {mnt}.",
        failure_message=f"Failed to mount {dev} at {mnt}.",
    )


@app.post("/lvm/cluster-resources")
def lvm_cluster_resources(request: Request, vg: str=Form(...)):
    rc, out, err = ha.create_clustered_lvm_resources(vg)
    return _tuple_operation_response(
        request,
        "/lvm",
        rc,
        out,
        err,
        success_message=f"Cluster resources configured for volume group {vg}.",
        failure_message=f"Failed to configure cluster resources for volume group {vg}.",
    )

# --- Shares ---
@app.get("/shares", response_class=HTMLResponse)
def shares_page(request: Request):
    user = get_current_user(request)
    if not user: return RedirectResponse("/login", 307)
    data = shares.shares_page()
    context = {"request": request, "user": user, **data}
    return templates.TemplateResponse("shares.html", context)

@app.post("/shares/nfs")
def add_nfs(request: Request, path: str=Form(...), clients: str=Form(...), opts: str=Form("rw,sync,no_root_squash"), original_path: str=Form("")):
    try:
        result = shares.add_nfs(path, clients, opts, original_path or None)
    except Exception as exc:  # pragma: no cover - runtime errors bubble to UI
        return _operation_response(request, "/shares", False, str(exc), 400)

    export_path = result.get("path", path)
    message = f"NFS export configured for {export_path}."
    return _operation_response(request, "/shares", True, message, 200)

@app.post("/shares/nfs/delete")
def delete_nfs(request: Request, path: str=Form(...)):
    try:
        result = shares.delete_nfs(path)
    except Exception as exc:  # pragma: no cover - runtime errors bubble to UI
        return _operation_response(request, "/shares", False, str(exc), 400)

    export_path = result.get("path", path)
    message = f"NFS export removed for {export_path}."
    return _operation_response(request, "/shares", True, message, 200)

@app.post("/shares/smb")
def add_smb(request: Request, name: str=Form(...), path: str=Form(...), options: str=Form("browseable = yes\n   writable = yes"), original_name: str=Form("")):
    try:
        result = shares.add_smb(name, path, options, original_name or None)
    except Exception as exc:  # pragma: no cover - runtime errors bubble to UI
        return _operation_response(request, "/shares", False, str(exc), 400)

    share_path = result.get("path", path)
    message = f"SMB share '{name}' now serves {share_path}."
    return _operation_response(request, "/shares", True, message, 200)

@app.post("/shares/smb/delete")
def delete_smb(request: Request, name: str=Form(...)):
    try:
        result = shares.delete_smb(name)
    except Exception as exc:  # pragma: no cover - runtime errors bubble to UI
        return _operation_response(request, "/shares", False, str(exc), 400)

    share_name = result.get("name", name)
    message = f"SMB share '{share_name}' removed."
    return _operation_response(request, "/shares", True, message, 200)

@app.post("/shares/smb/users")
def add_smb_user(request: Request, username: str=Form(...), password: str=Form(...)):
    try:
        result = shares.smb_add_user(username, password)
    except Exception as exc:  # pragma: no cover - runtime errors bubble to UI
        return _operation_response(request, "/shares", False, str(exc), 400)

    user = result.get("user", username)
    message = f"Samba user '{user}' configured."
    return _operation_response(request, "/shares", True, message, 200)

@app.post("/shares/smb/users/delete")
def delete_smb_user(request: Request, username: str=Form(...)):
    try:
        result = shares.smb_delete_user(username)
    except Exception as exc:  # pragma: no cover - runtime errors bubble to UI
        return _operation_response(request, "/shares", False, str(exc), 400)

    user = result.get("user", username)
    message = f"Samba user '{user}' removed."
    return _operation_response(request, "/shares", True, message, 200)

# --- SAN ---
@app.get("/san", response_class=HTMLResponse)
def san_page(request: Request):
    user = get_current_user(request)
    if not user: return RedirectResponse("/login", 307)
    data = san.san_page()
    context = {"request": request, "user": user, **data}
    return templates.TemplateResponse("san.html", context)

@app.post("/san/scst/target")
def san_scst_target(request: Request, iqn: str=Form(...)):
    rc, out, err = san.scst_create_iscsi_target(iqn)
    return _tuple_operation_response(
        request,
        "/san",
        rc,
        out,
        err,
        success_message=f"SCST iSCSI target {iqn} created.",
        failure_message=f"Failed to create SCST target {iqn}.",
    )


@app.post("/san/scst/target/state")
def san_scst_target_state(request: Request, driver: str=Form(...), target: str=Form(...), state: str=Form(...)):
    desired = (state or "").strip().lower()
    enable = desired == "enable"
    rc, out, err = san.scst_set_target_enabled(driver, target, enable)
    action_word = "enabled" if enable else "disabled"
    return _tuple_operation_response(
        request,
        "/san",
        rc,
        out,
        err,
        success_message=f"SCST target {target} ({driver}) {action_word}.",
        failure_message=f"Failed to set SCST target {target} ({driver}) {action_word}.",
    )


@app.post("/san/scst/device")
def san_scst_device(request: Request, lv_path: str=Form(...), device_name: str=Form(...)):
    rc, out, err = san.scst_create_vdisk(device_name, lv_path)
    return _tuple_operation_response(
        request,
        "/san",
        rc,
        out,
        err,
        success_message=f"VDisk {device_name} created for {lv_path}.",
        failure_message=f"Failed to create VDisk {device_name} for {lv_path}.",
    )

@app.post("/san/scst/map")
def san_scst_map(request: Request, target: str=Form(...), device_name: str=Form(...), lun: str=Form(...)):
    driver, target_name = san.parse_target_form_value(target)
    rc, out, err = san.scst_map_lun(driver, target_name, device_name, lun)
    return _tuple_operation_response(
        request,
        "/san",
        rc,
        out,
        err,
        success_message=f"VDisk {device_name} exposed as LUN {lun} on {target_name} ({driver}).",
        failure_message=f"Failed to map {device_name} to {target_name} ({driver}).",
    )


@app.post("/san/scst/unmap")
def san_scst_unmap(request: Request, driver: str=Form(...), target: str=Form(...), lun: str=Form(...)):
    rc, out, err = san.scst_unmap_lun(driver, target, lun)
    return _tuple_operation_response(
        request,
        "/san",
        rc,
        out,
        err,
        success_message=f"LUN {lun} removed from {target} ({driver}).",
        failure_message=f"Failed to remove LUN {lun} from {target} ({driver}).",
    )


# --- HA ---
@app.get("/ha", response_class=HTMLResponse)
def ha_page(request: Request):
    user = get_current_user(request)
    if not user: return RedirectResponse("/login", 307)
    rc, out, err = ha.ha_page()
    cluster_configured = rc == 0
    status_output = out if cluster_configured else (err or out)
    resources = ha.list_resources() if cluster_configured else []
    context = {
        "request": request,
        "user": user,
        "status": status_output,
        "cluster_configured": cluster_configured,
        "cluster_started": ha.cluster_started(),
        "cluster_enabled": ha.cluster_enabled(),
        "resources": resources,
    }
    return templates.TemplateResponse("ha.html", context)

@app.post("/ha/auth")
def ha_auth(request: Request, nodes: str=Form(...), user: str=Form("hacluster"), password: str=Form("hacluster")):
    rc, out, err = ha.ha_auth(nodes, user, password)
    return _tuple_operation_response(
        request,
        "/ha",
        rc,
        out,
        err,
        success_message=f"Authenticated nodes {nodes} for user {user}.",
        failure_message=f"Failed to authenticate nodes {nodes} for user {user}.",
    )

@app.post("/ha/setup")
def ha_setup(request: Request, name: str=Form(...), nodes: str=Form(...)):
    rc, out, err = ha.ha_setup(name, nodes)
    return _tuple_operation_response(
        request,
        "/ha",
        rc,
        out,
        err,
        success_message=f"Cluster {name} configured for nodes {nodes}.",
        failure_message=f"Failed to configure cluster {name} for nodes {nodes}.",
    )

@app.post("/ha/start")
def ha_start(request: Request):
    rc, out, err = ha.ha_start()
    return _tuple_operation_response(
        request,
        "/ha",
        rc,
        out,
        err,
        success_message="Cluster services started.",
        failure_message="Failed to start cluster services.",
    )

@app.post("/ha/enable")
def ha_enable(request: Request):
    rc, out, err = ha.ha_enable()
    return _tuple_operation_response(
        request,
        "/ha",
        rc,
        out,
        err,
        success_message="Cluster services enabled at boot.",
        failure_message="Failed to enable cluster services at boot.",
    )

@app.post("/ha/stop")
def ha_stop(request: Request):
    rc, out, err = ha.ha_stop()
    return _tuple_operation_response(
        request,
        "/ha",
        rc,
        out,
        err,
        success_message="Cluster services stopped.",
        failure_message="Failed to stop cluster services.",
    )

@app.post("/ha/disable")
def ha_disable(request: Request):
    rc, out, err = ha.ha_disable()
    return _tuple_operation_response(
        request,
        "/ha",
        rc,
        out,
        err,
        success_message="Cluster services disabled at boot.",
        failure_message="Failed to disable cluster services at boot.",
    )

@app.post("/ha/resource/restart")
def ha_resource_restart(request: Request, name: str=Form(...)):
    rc, out, err = ha.pcs_resource_restart(name)
    return _tuple_operation_response(
        request,
        "/ha",
        rc,
        out,
        err,
        success_message=f"Resource {name} restarted.",
        failure_message=f"Failed to restart resource {name}.",
    )

@app.post("/ha/resource/delete")
def ha_resource_delete(request: Request, name: str=Form(...)):
    rc, out, err = ha.pcs_resource_delete(name)
    return _tuple_operation_response(
        request,
        "/ha",
        rc,
        out,
        err,
        success_message=f"Resource {name} removed.",
        failure_message=f"Failed to remove resource {name}.",
    )

@app.get("/home", response_class=HTMLResponse)    
async def read_root(request: Request):
    user = get_current_user(request)
    if not user: return RedirectResponse("/login", 307)

    logger.info("Rendered home page with disk usage chart.")
    context = {
        "request": request,
        "user": get_current_user(request),
    }
    return templates.TemplateResponse("home.html", context)

@app.get("/performonitor", response_class=HTMLResponse)
async def performonitor(request: Request):
    user = get_current_user(request)
    if not user: return RedirectResponse("/login", 307)

    logger.info("Rendered performance monitor page.")
    context = {
        "request": request,
    }
    return templates.TemplateResponse("performonitor.html", context)

@app.get("/logs", response_class=HTMLResponse)
async def logs_page(request: Request):
    user = get_current_user(request)
    if not user: return RedirectResponse("/login", 307)

    logger.info("Rendered system logs page.")
    context = {
        "request": request,
    }
    return templates.TemplateResponse("logs.html", context)

@app.get("/stream-logs")
async def stream_logs(request: Request):
    user = get_current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Unauthorized")

    logger.info("Client connected to journald log stream.")
    return StreamingResponse(journal_generator(), media_type="text/event-stream")


@app.post("/api/monit-settings")
async def save_monit_settings(request: Request, settings: MonitSettings):
    user = get_current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Unauthorized")

    normalized = _normalize_monit_settings(settings)
    config_block = _render_monit_config(normalized)
    config_path = _default_monit_config_path()
    try:
        _write_monit_config(config_path, config_block)
    except OSError as exc:
        logger.error("Failed to write Monit config at %s: %s", config_path, exc)
        raise HTTPException(status_code=500, detail="Failed to save Monit settings.") from exc

    return {
        "message": "Monit settings saved.",
        "path": str(config_path),
    }


@app.get("/api/disk_usage/{index}", response_model=list[list])
async def get_disk_usage(index: int, request: Request):
    """
    Endpoint to provide disk usage data for the Total Capacity pie chart
    """

    partitions = GSPSUtil_instance.get_disk_partition_usages()
    mountpoints = []
    mountpoints.append("/")
    for partition in partitions:
        mnt = partition.mountpoint
        if mnt.startswith("/mnt/") or mnt.startswith("/media/"):
            mountpoints.append(mnt)
    logger.info(f"Disk usage data requested for mountpoint : {mountpoints[index]}")
    disk_usage = GSPSUtil_instance.get_disk_usage(mountpoints[index])
    used = round(disk_usage.used / (1024**3), 2)
    available = round(disk_usage.free / (1024**3), 2)
    # Format for Google Charts: [['Usage', 'Percentage'], ['Used', 70], ['Free', 30]]
    pieChartData = [
            ['Usage', 'Percentage'],
            [f'Free Size ({available})', available],
            [f'Used Size ({used})', used]
        ]
    return JSONResponse(pieChartData)

"""
    disk_io endpoint to provide disk I/O data for the line chart in the home page
    and performance monitor page.
    History is kept in io_history deque and performance_history deque.
    /api/disk_io/1 returns the io_history data
    /api/disk_io/2 returns the performance_history data
"""
@app.get("/api/disk_io/{history_type}", response_model=list[ioData])
async def get_disk_io(history_type: int, request: Request):
    logger.info(f"Disk I/O data requested. History length: {len(io_history)}")
    return get_disk_data(history_type)

@app.get("/api/cpu_usage", response_model=list[cpuData])
async def get_cpu_usage(request: Request):
    logger.info(f"CPU usage data requested. CPU history length: {len(cpu_history)}")
    return get_cpu_usage_data()

@app.get("/license/install")
async def install_license(request: Request):
    """
    Entry point to either create and configure a new lincense file or 
    modify an existing one.
    The license information is stored in the data folder and has a demo 
    expiration date and a list of options.
    No need to be logged in to install or update the license.
    A special separate password will need to be entered after entering the install/license path
    if password is acepted then the license page will be displayed, 
    otherwise an error message will be shown.
    """

    return templates.TemplateResponse("license_password.html", {"request": request})

@app.post("/license/validate")
def do_validate_license_pwd(request: Request, license_password: str=Form(...)):
    """ 
    Validate license password and display license options if valid. 
    The license password is stored encrypted in config.ini file.
    if the password is correct, a JWT token is generated and stored in the session
    """
    config = configparser.ConfigParser()
    config.read("app/config.ini")
    logger.info(f"Validating license password.")
    if 'License' in config:
        hash_from_config = config.get('License', 'license_pwd', fallback=None)
        license_user = config.get('License', 'license_user', fallback="gatestorlicense")
        hasher = HashPasswords()
        if hasher.verify_password(license_password, hash_from_config):
            # generate a JWT token and store it in the cookie            
            jwtToken = forgotpassword.generatejwt(license_user)
            resp = RedirectResponse("/license/edit_license", status_code=302)
            resp.set_cookie(key="jwt_token", value=jwtToken, httponly=True, max_age=3600)
            return resp
        else:
            return HTMLResponse(content="<h3>Invalid Password</h3>", status_code=403)
    else:
        return HTMLResponse(content="<h3>License section not found in config.ini</h3>", status_code=403)
    
@app.get("/license/edit_license")
def edit_license(request: Request):
    """
    Entry point to either create or modify an existing license.
    First verify if cookie has the jwtoken.
    The license information is stored in the data folder and has a demo 
    expiration date and a list of options.
    No need to be logged in to install or update the license.
    A special separate password will need to be entered after entering the install/license path
    if password is acepted then the license page will be displayed, 
    otherwise an error message will be shown.
    """

    config = configparser.ConfigParser()
    config.read("app/config.ini")
    license_user = config.get('License', 'license_user', fallback="gatestorlicense")
    jwt = request.cookies.get('jwt_token')
    if not jwt and forgotpassword.verifyjwt(jwt) != license_user:
        return HTMLResponse(content="<h3>Unauthorized. Please enter the license password.</h3>", status_code=403)
   
    mgr = License()
    result = mgr.get_license()

    logger.info(f"get_license result: {result.result}, message: {result.message}")
    if result.data is not None:
        options = result.data['properties']['options']
        license_data = {
            'name': result.data['properties']['name'],
            'is_demo': result.data['properties']['is_demo'],
            'expiration_date': result.data['properties']['expiration_date']
        }
    else:
        options = {}
        license_data = {
            'name': '',
            'is_demo': True,
            'expiration_date': datetime.datetime.now().strftime("%Y-%m-%d")
        }
    message = result.message
    match result.result:
        case ErrorCodes.SUCCESS:
            logger.info(message)
        case ErrorCodes.FILE_NOT_FOUND:
            logger.info('New License' )
            message = "Create New License. Enter the license information and options below."
        case ErrorCodes.INVALID_LICENSE:
            logger.info('Invalid License. Error: ' +  result.message)
            message = "Invalid License. A New license will be created. " 
        case ErrorCodes.LICENSE_EXPIRED:
            logger.info('Expired License')
            message = result.message + " Set Is Demo to No or enter a new Expiration Date."
               
    return templates.TemplateResponse(
        request=request,
        name = "license_form.html", 
        context = {"message": message, "license": license_data, "options": options}
        )


@app.post('/license/save')
async def update_license(request: Request
                         , name: str = Form(..., description="The name of the license")
                         , is_demo: bool = Form(..., description="Indicates if the license is a demo license")
                         , expiration_date: Optional[datetime.datetime] = Form(None, description="The expiration date of the license in YYYY-MM-DD format")
                         , capacity: str = Form(..., description="The capacity of the license (e.g., 100TB, 200TB, etc.)")
                         , storage_mode: str = Form(..., description="The storage mode of the license (e.g., iSCSI, FC SAN, NAS, ALL)")
                         , clustering: str = Form(..., description="The clustering option for the license (e.g., Disabled, Active/Active, Enabled)")
                         , cache: str = Form(..., description="The cache option for the license (e.g., Enabled, Disabled)")
                         , tiering: str = Form(..., description="The tiering option for the license (e.g., Enabled, Disabled)")
                         , replication: str = Form(..., description="The replication option for the license (e.g., Disabled, Async, Sync)")
                         , snapshots: str = Form(..., description="The snapshots option for the license (e.g., Enabled, Disabled)")
                         , volume_clones: str = Form(..., description="The volume clones option for the license (e.g., Enabled, Disabled)")
                         , encryption: str = Form(..., description="The encryption option for the license (e.g., Enabled, Disabled)")
                         , thin_provisioning: str = Form(...)
                         , dedup_compression: str = Form(...)   
                         , omnibus: str = Form(..., description="The omnibus option for the license (e.g., Disabled, Transparent, Non Transparent)")
):
    """
    Endpoint to update existing license information.
    """
    config = configparser.ConfigParser()
    config.read("app/config.ini")
    license_user = config.get('License', 'license_user', fallback="gatestorlicense")
    jwt = request.cookies.get('jwt_token')
    if not jwt and forgotpassword.verifyjwt(jwt) != license_user:
        return HTMLResponse(content="<h3>Unauthorized. Please enter the license password.</h3>", status_code=403)

    mgr = License()
    options = Options(
        capacity = capacity,
        storage_mode = storage_mode,
        clustering = clustering,
        cache = cache,
        tiering = tiering,
        replication = replication,
        snapshot = snapshots,
        clones = volume_clones,
        encryption = encryption,
        thin_provisioning = thin_provisioning,
        compression = dedup_compression,
        omnibus = omnibus    
    )
    result = mgr.write_license(name=name,is_demo=is_demo, expiration_date=expiration_date.strftime("%Y-%m-%d") if is_demo else None, options=options)
    if result.result == ErrorCodes.SUCCESS:
        logger.info("License updated successfully.")
        return RedirectResponse(url="/", status_code=302)
    else:
        logger.error(f"Error updating license: {result.message}")
        return HTMLResponse(content=f"<h3>Error updating license: {result.message}</h3>", status_code=500)

@app.get("/license/options")
async def display_options(request: Request):
    """
    Entry point to dislay the license options 
    The license JSON file is expected to be in the data folder.
    """
    mgr = License()
    result = mgr.get_license()
    if result.result == ErrorCodes.SUCCESS and result.data is not None:
        options = result.data['properties']['options']
        data = json.dumps(options, indent=4)
        return HTMLResponse(f"<pre>{data}</pre>")
    else:
        return HTMLResponse(content=f"<h3>Error retrieving license options: {result.message}, {result.result}</h3>", status_code=404)

@app.get("/license/check_option/{option_name}")
async def check_option(request: Request, option_name: str):
    """
    Endpoint to retrieve a given license option.
    """
    mgr = License()
    result = mgr.check_license_option(option_name)
    if result.result == ErrorCodes.SUCCESS and result.data is not None:
        return HTMLResponse(f"<h3>Option '{option_name}' is: {result.data}</h3>")
    else:
        return HTMLResponse(f"<h3>Option '{option_name}', Not found</h3>", status_code=404)

# main module entry point 
# to run app type: python -m app.main
if __name__ == "__main__":
    import uvicorn
    logger.info("Starting sysstatapp FastAPI server.")
    uvicorn.run(app, host="127.0.0.1", port=8000)
