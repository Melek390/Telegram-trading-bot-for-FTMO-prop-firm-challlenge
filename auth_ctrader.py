"""
auth_ctrader.py — one-time OAuth2 flow to get cTrader access token.

Redirect URI to register in openapi.ctrader.com:  http://localhost
Run: python auth_ctrader.py
"""

import os
import re
import webbrowser
from pathlib import Path
from urllib.parse import urlencode, urlparse, parse_qs

import requests
from dotenv import load_dotenv

ENV_PATH = Path(__file__).parent / ".env"
load_dotenv(ENV_PATH)

CLIENT_ID     = os.environ["CTRADER_CLIENT_ID"]
CLIENT_SECRET = os.environ["CTRADER_CLIENT_SECRET"]

REDIRECT_URI  = "http://localhost"
# cTrader moved their OAuth endpoints (the old connect.spotware.com ones 400 now)
AUTH_URL      = "https://id.ctrader.com/my/settings/openapi/grantingaccess"   # NO trailing slash (slash before ?query 404s)
TOKEN_URL     = "https://openapi.ctrader.com/apps/token"


def write_token_to_env(token: str):
    text = ENV_PATH.read_text(encoding="utf-8")
    if re.search(r"^CTRADER_ACCESS_TOKEN=.*$", text, re.MULTILINE):
        text = re.sub(r"^CTRADER_ACCESS_TOKEN=.*$", f"CTRADER_ACCESS_TOKEN={token}", text, flags=re.MULTILINE)
    else:
        text += f"\nCTRADER_ACCESS_TOKEN={token}\n"
    ENV_PATH.write_text(text, encoding="utf-8")


def main():
    params = {
        "client_id":    CLIENT_ID,
        "redirect_uri": REDIRECT_URI,
        "scope":        "trading",
        "product":      "web",
    }
    url = f"{AUTH_URL}?{urlencode(params)}"

    print("Opening browser — log in and approve access.")
    print("The browser will redirect to localhost (page won't load — that's fine).")
    print("Copy the full URL from the address bar and paste it here.\n")
    webbrowser.open(url)

    pasted = input("Paste the full redirect URL here: ").strip()

    parsed = urlparse(pasted)
    params = parse_qs(parsed.query)
    if "code" not in params:
        print("No code found in URL. Make sure you copied the full address bar URL.")
        return

    auth_code = params["code"][0]
    print("Exchanging code for access token...")

    # cTrader's token endpoint expects a GET with query params
    resp = requests.get(TOKEN_URL, params={
        "grant_type":    "authorization_code",
        "code":          auth_code,
        "redirect_uri":  REDIRECT_URI,
        "client_id":     CLIENT_ID,
        "client_secret": CLIENT_SECRET,
    })
    if resp.status_code != 200:
        print(f"Token request failed ({resp.status_code}):\n{resp.text}")
        return
    data = resp.json()
    if "access_token" not in data:
        print(f"No access_token in response:\n{data}")
        return

    access_token  = data["access_token"]
    refresh_token = data.get("refresh_token", "")

    write_token_to_env(access_token)
    print(f"\nDone. Access token written to .env")
    if refresh_token:
        print(f"Refresh token (store safely): {refresh_token}")


if __name__ == "__main__":
    main()
