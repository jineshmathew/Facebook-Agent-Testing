"""One-time Facebook sign-in for Meta's Ads MCP server (OAuth 2.0 + PKCE).

Run from adk-workspace:
  .venv312/bin/python facebook_ads_agent/meta_login.py

Opens your browser at Facebook's login, catches the redirect on localhost,
exchanges the code for an access token and saves it to .meta_oauth.json
(next to this file, readable only by you). The agent reads it from there.
Meta issues no refresh tokens here, so run this again when the token expires.
"""
import base64, hashlib, http.server, json, os, secrets, sys, time, urllib.parse, urllib.request, webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
TOKEN_FILE = os.path.join(HERE, ".meta_oauth.json")
CLIENT_FILE = os.path.join(HERE, ".meta_oauth_client.json")

AS_METADATA = "https://www.facebook.com/.well-known/oauth-authorization-server/ads"
RESOURCE = "https://mcp.facebook.com/ads"
PORT = int(os.getenv("META_OAUTH_PORT", "8765"))
REDIRECT_URI = f"http://localhost:{PORT}/callback"
# Read-only scopes plus the one Meta's MCP server requires. Add ads_management only if you want writes.
SCOPES = os.getenv("META_OAUTH_SCOPES", "ads_read ads_mcp_management business_management pages_show_list")


def load_env():
    path = os.path.join(HERE, ".env")
    if os.path.exists(path):
        for line in open(path):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip("\"'"))


def http_json(url, data=None, headers=None):
    req = urllib.request.Request(url, data=data, headers={"User-Agent": "adk-meta-login", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        sys.exit(f"HTTP {e.code} from {url}:\n{e.read().decode(errors='replace')}")


def save_private(path, obj):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(obj, f, indent=2)


def get_client_id(meta):
    """META_OAUTH_CLIENT_ID if set (your app id, with REDIRECT_URI added to its Valid OAuth Redirect URIs);
    otherwise register a client with Meta's dynamic registration endpoint once and reuse it."""
    own = os.getenv("META_OAUTH_CLIENT_ID") or os.getenv("META_APP_ID")
    if own:
        return own
    if os.path.exists(CLIENT_FILE):
        c = json.load(open(CLIENT_FILE))
        if c.get("redirect_uri") == REDIRECT_URI:
            return c["client_id"]
    print("Registering an OAuth client with Meta (one time)...")
    body = json.dumps({
        "client_name": "ADK Facebook Ads Agent",
        "redirect_uris": [REDIRECT_URI],
        "grant_types": ["authorization_code"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
    }).encode()
    reg = http_json(meta["registration_endpoint"], body, {"Content-Type": "application/json"})
    save_private(CLIENT_FILE, {"client_id": reg["client_id"], "redirect_uri": REDIRECT_URI})
    return reg["client_id"]


def wait_for_code(expected_state):
    result = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            if u.path != "/callback":
                self.send_response(404); self.end_headers(); return
            q = dict(urllib.parse.parse_qsl(u.query))
            result.update(q)
            ok = "code" in q and q.get("state") == expected_state
            self.send_response(200); self.send_header("Content-Type", "text/html"); self.end_headers()
            msg = "Signed in. You can close this tab." if ok else f"Sign-in failed: {q.get('error_description') or q.get('error') or 'state mismatch'}"
            self.wfile.write(f"<html><body style='font-family:sans-serif'><h3>{msg}</h3></body></html>".encode())

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("localhost", PORT), Handler)
    srv.timeout = 300
    while "code" not in result and "error" not in result:
        srv.handle_request()
    srv.server_close()
    if result.get("state") != expected_state:
        sys.exit("State mismatch; aborting.")
    if "error" in result:
        sys.exit(f"Sign-in failed: {result.get('error_description') or result['error']}")
    return result["code"]


def main():
    load_env()
    meta = http_json(AS_METADATA)
    client_id = get_client_id(meta)

    verifier = base64.urlsafe_b64encode(secrets.token_bytes(48)).rstrip(b"=").decode()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(24)

    auth_url = meta["authorization_endpoint"] + "?" + urllib.parse.urlencode({
        "client_id": client_id,
        "redirect_uri": REDIRECT_URI,
        "response_type": "code",
        "scope": SCOPES,
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "resource": RESOURCE,
    })
    print("Opening Facebook sign-in in your browser. If it doesn't open, visit:\n\n" + auth_url + "\n")
    webbrowser.open(auth_url)
    code = wait_for_code(state)

    tok = http_json(meta["token_endpoint"], urllib.parse.urlencode({
        "grant_type": "authorization_code",
        "client_id": client_id,
        "code": code,
        "redirect_uri": REDIRECT_URI,
        "code_verifier": verifier,
        "resource": RESOURCE,
        # Facebook apps usually require the app secret when exchanging the code.
        **({"client_secret": os.environ["META_APP_SECRET"]}
           if client_id == os.getenv("META_APP_ID") and os.getenv("META_APP_SECRET") else {}),
    }).encode(), {"Content-Type": "application/x-www-form-urlencoded"})

    if "access_token" not in tok:
        sys.exit(f"No access token in response: {list(tok)}")
    expires_in = tok.get("expires_in")
    save_private(TOKEN_FILE, {
        "access_token": tok["access_token"],
        "token_type": tok.get("token_type", "bearer"),
        "scope": tok.get("scope", SCOPES),
        "obtained_at": int(time.time()),
        "expires_at": int(time.time()) + int(expires_in) if expires_in else None,
    })
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(time.time() + int(expires_in))) if expires_in else "unknown"
    print(f"Saved token to {TOKEN_FILE} (expires: {when}).")


if __name__ == "__main__":
    main()
