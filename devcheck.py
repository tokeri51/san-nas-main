#!/usr/bin/env python3
"""
SAN-NAS Developer Consistency Check (refined)
"""

import importlib
from fastapi.routing import APIRoute

print("🔍 Running SAN-NAS backend/frontend consistency check...\n")

# --- Import main app and submodules ---
modules = {}
for name in ["main", "lvm", "network", "shares", "san", "ha"]:
    try:
        modules[name] = importlib.import_module(f"app.{name}")
    except Exception as e:
        print(f"❌ Failed to import app.{name}: {e}")

app = getattr(modules.get("main"), "app", None)
if not app:
    print("❌ Could not load FastAPI app from app/main.py")
    exit(1)

# --- Known page routes handled in main.py ---
page_routes = ["/network", "/lvm", "/shares", "/san", "/ha"]

missing_routes = []
for route in app.routes:
    if not isinstance(route, APIRoute):
        continue

    path = route.path
    fn_name = route.name

    # Skip top-level page routes (they live in main.py)
    if path in page_routes:
        continue

    # Determine backend by path
    backend = None
    if "lvm" in path:
        backend = modules.get("lvm")
    elif "network" in path:
        backend = modules.get("network")
    elif "share" in path or "smb" in path or "nfs" in path:
        backend = modules.get("shares")
    elif "san" in path:
        backend = modules.get("san")
    elif "ha" in path:
        backend = modules.get("ha")

    if backend and not hasattr(backend, fn_name):
        missing_routes.append((path, fn_name, backend.__name__))

if missing_routes:
    print("❌ Missing backend implementations for routes:")
    for path, name, mod in missing_routes:
        print(f"  - {path:<40} expects {name}() in {mod}")
else:
    print("✅ All FastAPI routes have matching backend functions.")
