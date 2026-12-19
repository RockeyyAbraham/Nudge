import os
from urllib.parse import quote

from dotenv import load_dotenv
from flask import Blueprint, jsonify, redirect, request
from supabase import Client, ClientOptions, create_client

env_path = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '.env'))
load_dotenv(env_path)

supabase_url = os.environ.get("SUPABASE_URL")
# Use SUPABASE_ANON_KEY as primary, fallback to SUPABASE_KEY
supabase_key = os.environ.get("SUPABASE_ANON_KEY") or os.environ.get("SUPABASE_KEY")

try:
    if supabase_url and supabase_key:
        supabase: Client = create_client(supabase_url, supabase_key)
        print("INFO: auth.py public client initialized successfully.")
    else:
        supabase = None
        print("WARNING: auth.py public client could not be initialized (missing config).")
except Exception as e:
    supabase = None
    print(f"ERROR: Failed to initialize auth.py public client: {e}")

auth_bp = Blueprint('auth', __name__)
REFRESH_COOKIE = "nudge_refresh"
AUTH_COOKIE_PATH = "/api/auth"


def _session_client():
    return create_client(supabase_url, supabase_key,
                         options=ClientOptions(auto_refresh_token=False, persist_session=True))


def _session_response(session, **payload):
    response = jsonify({"status": "success", "session_token": _session_token(session), **payload})
    response.headers["Cache-Control"] = "no-store"
    refresh_token = _value(session, "refresh_token")
    if refresh_token:
        response.set_cookie(REFRESH_COOKIE, refresh_token, httponly=True, secure=request.is_secure,
                            samesite="Lax", path=AUTH_COOKIE_PATH)
    else:
        response.delete_cookie(REFRESH_COOKIE, path=AUTH_COOKIE_PATH)
    return response


@auth_bp.before_request
def _protect_session_requests():
    if request.method == "POST" and request.endpoint in {
        "auth.login", "auth.verify_otp", "auth.refresh", "auth.oauth_session", "auth.logout",
    }:
        origin = request.headers.get("Origin")
        if origin and origin != request.host_url.rstrip("/"):
            return _json_error("Use the Nudge site to manage your session.", 403)


def _auth_payload(response):
    user = getattr(response, "user", None)
    session = getattr(response, "session", None)

    if isinstance(response, dict):
        user = response.get("user")
        session = response.get("session")

    return user, session


def _value(obj, key, default=None):
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _session_token(session):
    return _value(session, "access_token")


def _json_error(message, status_code):
    return jsonify({"status": "error", "message": message}), status_code


def _safe_error_message(error):
    """Map unexpected/internal errors (DNS failures, timeouts, connection
    drops talking to Supabase) to a friendly message instead of leaking the
    raw exception text (e.g. "[Errno 11001] getaddrinfo failed") to the UI."""
    error_text = str(error).lower()
    network_markers = (
        "getaddrinfo failed",
        "errno 11001",
        "name or service not known",
        "connection refused",
        "connectionerror",
        "timed out",
        "timeout",
        "max retries exceeded",
        "network is unreachable",
    )
    if any(marker in error_text for marker in network_markers):
        print(f"ERROR: network failure talking to Supabase: {error}")
        return "Couldn't reach the server. Check your internet connection and try again."

    return str(error)


def _require_supabase():
    if not supabase:
        return _json_error("Supabase is not configured", 500)
    return None


def _is_duplicate_signup_error(error_message):
    duplicate_markers = [
        "already registered",
        "already exists",
        "user already registered",
        "email_exists",
        "conflict",
        "409",
    ]
    return any(marker in error_message for marker in duplicate_markers)


def _signup_response_is_existing_account(response):
    user, _ = _auth_payload(response)
    identities = _value(user, "identities")
    return isinstance(identities, list) and len(identities) == 0


def _service_supabase():
    supabase_url = os.environ.get("SUPABASE_URL")
    service_key = (
        os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
        or os.environ.get("SUPABASE_SERVICE_KEY")
    )

    if not supabase_url or not service_key:
        return None

    return create_client(supabase_url, service_key)


def _email_exists(email):
    service_client = _service_supabase()
    if not service_client:
        return None

    try:
        page = 1
        per_page = 1000
        while True:
            users_response = service_client.auth.admin.list_users({
                "page": page,
                "per_page": per_page,
            })
            users = getattr(users_response, "users", None) or []

            for user in users:
                if (_value(user, "email") or "").lower() == email.lower():
                    return True

            if len(users) < per_page:
                return False

            page += 1
    except Exception:
        return None


@auth_bp.route('/signup', methods=['POST'])
def signup():
    try:
        config_error = _require_supabase()
        if config_error:
            return config_error

        data = request.get_json() or {}
        email = (data.get("email") or "").strip()
        password = data.get("password")

        if not email or not password:
            return _json_error("Email and password are required", 400)

        try:
            response = supabase.auth.sign_up({
                "email": email,
                "password": password,
            })

            if _signup_response_is_existing_account(response):
                return _json_error("Account already exists, please login", 409)

            return jsonify({
                "status": "success",
                "message": "OTP sent to your email",
            }), 201
        except Exception as auth_error:
            error_message = str(auth_error).lower()
            if _is_duplicate_signup_error(error_message):
                return _json_error("Account already exists, please login", 409)
            raise auth_error
    except Exception as error:
        return _json_error(_safe_error_message(error), 400)


@auth_bp.route('/verify-otp', methods=['POST'])
def verify_otp():
    try:
        config_error = _require_supabase()
        if config_error:
            return config_error

        data = request.get_json() or {}
        email = (data.get("email") or "").strip()
        token = (data.get("token") or data.get("otp") or "").strip()

        if not email or not token:
            return _json_error("Email and OTP are required", 400)

        client = _session_client()
        response = client.auth.verify_otp({
            "email": email,
            "token": token,
            "type": "signup",
        })
        user, session = _auth_payload(response)

        if not user:
            return _json_error("Invalid or expired OTP", 401)

        user_id = _value(user, "id")
        service_client = _service_supabase()
        client_to_use = service_client if service_client else client
        try:
            client_to_use.table("profiles").insert({
                "id": user_id,
                "profile_completed": False,
            }).execute()
        except Exception as profile_err:
            # If the database trigger already inserted the profile, we ignore the duplicate error
            err_msg = str(profile_err).lower()
            if "duplicate" not in err_msg and "already exists" not in err_msg and "23505" not in err_msg:
                raise profile_err

        return _session_response(session, message="OTP verified successfully",
                                 redirect="profilecompletion", user_id=user_id)
    except Exception as error:
        error_message = str(error).lower()
        if "duplicate" in error_message or "already exists" in error_message or "23505" in error_message:
            return _json_error("Profile already exists", 409)
        return _json_error(_safe_error_message(error), 400)


@auth_bp.route('/google-login', methods=['GET'])
def google_login():
    config_error = _require_supabase()
    if config_error:
        return config_error

    origin = request.host_url.rstrip("/")
    default_redirect = f"{origin}/login.html"
    redirect_to = request.args.get("redirect_to") or default_redirect

    # Only ever bounce back to our own origin — the query param just
    # picks the path, it can't be used to redirect through Supabase to
    # an attacker-controlled site.
    if not redirect_to.startswith(origin):
        redirect_to = default_redirect

    authorize_url = f"{supabase_url}/auth/v1/authorize?provider=google&redirect_to={quote(redirect_to, safe='')}"
    return redirect(authorize_url)


@auth_bp.route('/login', methods=['POST'])
def login():
    try:
        config_error = _require_supabase()
        if config_error:
            return config_error

        data = request.get_json() or {}
        email = (data.get("email") or "").strip()
        password = data.get("password")

        if not email or not password:
            return _json_error("Email and password are required", 400)

        client = _session_client()
        try:
            response = client.auth.sign_in_with_password({
                "email": email,
                "password": password,
            })
        except Exception as auth_error:
            error_message = str(auth_error).lower()
            if "email not confirmed" in error_message or "email_not_confirmed" in error_message:
                return _json_error("Email not confirmed. Please verify your email with the OTP first.", 401)

            if (
                "invalid login credentials" in error_message
                or "invalid credentials" in error_message
                or "401" in error_message
            ):
                email_exists = _email_exists(email)
                if email_exists is False:
                    return _json_error("No account found, please sign up", 404)
                return _json_error("Incorrect password", 401)

            if "not found" in error_message or "user_not_found" in error_message or "404" in error_message:
                return _json_error("No account found, please sign up", 404)

            raise auth_error

        user, session = _auth_payload(response)

        if not user or not session:
            return _json_error("Incorrect password", 401)

        user_id = _value(user, "id")
        profile_response = (
            client.table("profiles")
            .select("profile_completed")
            .eq("id", user_id)
            .execute()
        )
        profile_data = getattr(profile_response, "data", None) or []
        profile_completed = False

        if profile_data:
            profile_completed = bool(profile_data[0].get("profile_completed", False))

        redirect = "dashboard" if profile_completed else "profilecompletion"

        return _session_response(session, message="Login successful", redirect=redirect, user_id=user_id)
    except Exception as error:
        return _json_error(_safe_error_message(error), 400)


def _renew_session(refresh_token, access_token=None):
    if config_error := _require_supabase():
        return config_error
    try:
        client = _session_client()
        original = client.auth.get_user(access_token).user if access_token else None
        user, session = _auth_payload(client.auth.refresh_session(refresh_token))
        if (user and _session_token(session) and _value(session, "refresh_token")
                and (not access_token or (original and _value(original, "id") == _value(user, "id")))):
            return _session_response(session, user_id=_value(user, "id"))
    except Exception as error:
        if getattr(error, "status", None) not in (400, 401, 403):
            return _json_error("Session renewal is temporarily unavailable. Try again.", 503)
    response = jsonify({"status": "error", "message": "Your session has expired. Sign in to continue."})
    if not access_token:
        response.delete_cookie(REFRESH_COOKIE, path=AUTH_COOKIE_PATH)
    return response, 401


@auth_bp.post("/refresh")
def refresh():
    token = request.cookies.get(REFRESH_COOKIE)
    if not token:
        return _json_error("Your session has expired. Sign in to continue.", 401)
    return _renew_session(token)


@auth_bp.post("/oauth-session")
def oauth_session():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _json_error("Missing sign-in credentials.", 400)
    access, refresh_token = data.get("access_token"), data.get("refresh_token")
    if not all(isinstance(token, str) and token for token in (access, refresh_token)):
        return _json_error("Missing sign-in credentials.", 400)
    return _renew_session(refresh_token, access)


@auth_bp.post("/logout")
def logout():
    token = request.cookies.get(REFRESH_COOKIE)
    if token and supabase:
        try:
            client = _session_client()
            client.auth.refresh_session(token)
            client.auth.sign_out({"scope": "local"})
        except Exception:
            # Clear this browser even when the provider cannot revoke its session.
            pass
    response = jsonify({"status": "success", "message": "Logged out successfully"})
    response.delete_cookie(REFRESH_COOKIE, path=AUTH_COOKIE_PATH)
    return response


@auth_bp.route('/me', methods=['GET'])
def me():
    try:
        config_error = _require_supabase()
        if config_error:
            return config_error

        user, error_response = _get_user_from_bearer(request)
        if error_response:
            return error_response

        user_id = _value(user, "id")

        service_client = _service_supabase()
        client_to_use = service_client if service_client else supabase
        profile_response = (
            client_to_use.table("profiles")
            .select("full_name, university, semester, profile_completed")
            .eq("id", user_id)
            .execute()
        )
        profile_data = getattr(profile_response, "data", None) or []
        profile = profile_data[0] if profile_data else {}

        return jsonify({
            "status": "success",
            "user": {
                "id": user_id,
                "email": _value(user, "email"),
                "created_at": _value(user, "created_at"),
            },
            "profile": {
                "full_name": profile.get("full_name"),
                "university": profile.get("university"),
                "semester": profile.get("semester"),
                "profile_completed": bool(profile.get("profile_completed", False)),
            },
        }), 200
    except Exception:
        return _json_error("Your profile is temporarily unavailable. Try again.", 503)


def _get_user_from_bearer(request):
    """Resolve the caller's Supabase user from the Authorization header.

    Returns (user, error_response). On failure, `user` is None and
    `error_response` is a ready-to-return Flask response.
    """
    auth_header = request.headers.get("Authorization")
    if not auth_header:
        return None, _json_error("Missing Authorization header", 401)

    token = auth_header.removeprefix("Bearer ").strip()
    if not token:
        return None, _json_error("Missing session token", 401)

    try:
        response = supabase.auth.get_user(token)
    except Exception as error:
        if getattr(error, "status", None) in (400, 401, 403):
            return None, _json_error("Your session has expired. Sign in to continue.", 401)
        return None, _json_error("Sign-in verification is temporarily unavailable.", 503)
    user = getattr(response, "user", None)

    if not user:
        return None, _json_error("Invalid session token", 401)

    return user, None


@auth_bp.route('/update-profile', methods=['POST'])
def update_profile():
    try:
        config_error = _require_supabase()
        if config_error:
            return config_error

        user, error_response = _get_user_from_bearer(request)
        if error_response:
            return error_response

        user_id = _value(user, "id")

        data = request.get_json() or {}
        full_name = (data.get("full_name") or "").strip()
        university = (data.get("university") or "").strip()

        semester_val = data.get("semester")
        try:
            semester = int(semester_val) if semester_val is not None else None
        except ValueError:
            semester = None

        if not full_name or not university or semester is None:
            return _json_error("Name, university and semester are required", 400)

        service_client = _service_supabase()
        client_to_use = service_client if service_client else supabase

        client_to_use.table("profiles").update({
            "full_name": full_name,
            "university": university,
            "semester": semester,
        }).eq("id", user_id).execute()

        return jsonify({
            "status": "success",
            "message": "Profile updated successfully",
            "profile": {
                "full_name": full_name,
                "university": university,
                "semester": semester,
            },
        }), 200
    except Exception as error:
        return _json_error(_safe_error_message(error), 400)


@auth_bp.route('/change-password', methods=['POST'])
def change_password():
    try:
        config_error = _require_supabase()
        if config_error:
            return config_error

        user, error_response = _get_user_from_bearer(request)
        if error_response:
            return error_response

        email = _value(user, "email")

        data = request.get_json() or {}
        current_password = data.get("current_password")
        new_password = data.get("new_password")

        if not current_password or not new_password:
            return _json_error("Current and new password are required", 400)

        if len(new_password) < 6:
            return _json_error("New password must be at least 6 characters", 400)

        try:
            supabase.auth.sign_in_with_password({
                "email": email,
                "password": current_password,
            })
        except Exception:
            return _json_error("Current password is incorrect", 401)

        service_client = _service_supabase()
        if not service_client:
            return _json_error("Password changes are temporarily unavailable", 500)

        user_id = _value(user, "id")
        service_client.auth.admin.update_user_by_id(user_id, {"password": new_password})

        return jsonify({
            "status": "success",
            "message": "Password updated successfully",
        }), 200
    except Exception as error:
        return _json_error(_safe_error_message(error), 400)


@auth_bp.route('/complete-profile', methods=['POST'])
def complete_profile():
    try:
        config_error = _require_supabase()
        if config_error:
            return config_error

        user, error_response = _get_user_from_bearer(request)
        if error_response:
            return error_response

        user_id = _value(user, "id")

        data = request.get_json() or {}
        full_name = data.get("full_name", "").strip()
        university = data.get("university", "").strip()

        # Parse semester as int or leave as null if not specified/invalid
        semester_val = data.get("semester")
        try:
            semester = int(semester_val) if semester_val is not None else None
        except ValueError:
            semester = None

        service_client = _service_supabase()
        client_to_use = service_client if service_client else supabase

        # Update the profiles table
        client_to_use.table("profiles").update({
            "full_name": full_name,
            "university": university,
            "semester": semester,
            "profile_completed": True
        }).eq("id", user_id).execute()

        return jsonify({
            "status": "success",
            "message": "Profile completed successfully"
        }), 200
    except Exception as error:
        return _json_error(_safe_error_message(error), 400)
