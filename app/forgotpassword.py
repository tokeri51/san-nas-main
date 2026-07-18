"""
This module provides the logic the forgot password workflow
the user submits their username, if it exists an email is sent to the email address 
associated with the account with a link to reset the password. 
The link contains a token that is used to verify the user's identity 
and allow them to reset their password.
The token is typically time-limited for security reasons.
The token along with a timestamp and the username is stored in a JSON file.
When the user clicks the link in the email, the token is verified against the stored token
and timestamp to ensure it is valid and has not expired. 
If the token is valid, the user is allowed to reset their password.

The expiration time can be configured in the config.ini file under the [Users] section with the key 'forgotpwd_token_expiration_minutes'.
The token is generated using JWT (JSON Web Tokens) which allows us to securely encode
the username and expiration time in the token itself, eliminating the need for server-side
storage of tokens.
The secret key used for signing the JWT should be a secure random string in production
and should be at least 32 characters long
"""
import logging
import configparser
import jwt

from datetime import datetime, timedelta, timezone 
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from jinja2 import Environment, FileSystemLoader
import ssl
from .usermgr import UserManager

logging = logging.getLogger(__name__ + '.forgotpassword')
users = UserManager() # Simple user manager implemented as a JSON dictionary

config = configparser.ConfigParser()
config.read('./app/config.ini')
if 'Users' in config:
    expiration_minutes = config.getint('Users', 'expiration_minutes', fallback=15)
    secret_key = config.get('Users', 'secret_key', fallback='DefaultSecretKey')  # should be a secure random string in production
    algorithm = config.get('Users', 'algorithm', fallback='HS256')  # JWT signing algorithm
if 'email' in config:
    smtp_server = config.get('email', 'smtp_server')
    smtp_port = config.getint('email', 'smtp_port')
    sender_email = config.get('email', 'sender_email')
    sender_password = config.get('email', 'sender_password')
    subject = config.get('email', 'subject')
    logging.info(f"Email configuration loaded: SMTP Server={smtp_server}, SMTP Port={smtp_port}, Sender Email={sender_email}")
'''
token['username'], 
token['timestamp'] - when the token was created, 
token['jwttoken'] - the actual token string
'''

def generatejwt(username: str | None) -> str:
    # generate jwt token string,
    # username can be None for the license password validation, 
    # in which case we will use 'License' as the username
    if username is None:
        username = 'License'
    payload = {
        'username': username,
        'exp': datetime.now(timezone.utc) + timedelta(minutes=expiration_minutes)  # token expiration time
    }
    token = jwt.encode(payload, secret_key, algorithm=algorithm)
    return token

def verifyjwt(token):
    try:
        payload = jwt.decode(token, secret_key, algorithms=[algorithm])
        username = payload.get('username')
        if username != 'License':
            # check if the token matches the one stored for the user
            stored_token = users.get_jwt_token(username)
            if stored_token is None or stored_token != token:
                return None
            
        logging.info(f"Verified JWT token for user: {username}")
        return username
    except jwt.ExpiredSignatureError:
        logging.error("JWT token has expired")
        return None
    except jwt.InvalidTokenError:
        logging.error("Invalid JWT token")
        return None
    
async def send_password_reset_email(username, email, url):
    # generate jwt token
    token = generatejwt(username)
    # generate email content with the reset link containing the token
    reset_link = f"{url}?token={token}"
    receiver_email = email
    # Create the email content using Jinja2 template
    data = {
        'username': username,
        'reset_link': reset_link,
        'expiration_minutes': expiration_minutes
    }
    # Set up Jinja2 environment to load templates from the templates directory
    env = Environment(loader=FileSystemLoader('app/templates'))
    template = env.get_template('email_template.html')
    # Render the template with the dynamic data
    html_content = template.render(data)
    # --- 3. Construct the Email Message ---
    message = MIMEMultipart("alternative")
    message["Subject"] = subject
    message["From"] = sender_email
    message["To"] = receiver_email
    # Attach the HTML content to the email message
    # The second argument "html" specifies the content type
    part = MIMEText(html_content, "html")
    message.attach(part)
    # --- 4. Send the Email ---
    try:
        with smtplib.SMTP(smtp_server, smtp_port) as server:
            server.starttls()
            server.login(sender_email, sender_password)
            server.send_message(message)
            users.update_jwt_token(username, token)  # Store the token for later 
            logging.info(f"Password reset email sent successfully to {receiver_email}")
    except Exception as e:
        logging.error(f"Failed to send password reset email to {receiver_email}: {e}")
