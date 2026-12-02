"""Google sign-in as mfyn@. The first run (--setup) signs in through the
browser and saves a token on this PC; later runs reuse it."""
import json
import shutil

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

from . import config

ACCOUNT = "mfyn@nothingflatdigital.com"

GMAIL = "https://www.googleapis.com/auth/gmail.modify"  # read purchase emails and label them
DRIVE = "https://www.googleapis.com/auth/drive.file"    # only files this app creates: the MFYN Artists sheet
CALENDAR = "https://www.googleapis.com/auth/calendar.app.created"  # only calendars this app creates: Event Calendar
# Search YouTube and make the episode playlists. Google refuses to grant it in the
# same sign-in as drive.file, so it has a sign-in and token of its own (youtube_setup).
YOUTUBE = "https://www.googleapis.com/auth/youtube"

# What Acquire, Make Reels and Make Album Story need.
BASE_SCOPES = [GMAIL, DRIVE]
# What --setup asks for: everything, so one sign-in covers every automation.
SCOPES = BASE_SCOPES + [CALENDAR]


def setup(client_file):
    """Copy the OAuth client file into place and sign in as mfyn@."""
    config.APP_DIR.mkdir(parents=True, exist_ok=True)
    if str(client_file) != str(config.CLIENT_FILE):
        shutil.copyfile(client_file, config.CLIENT_FILE)
    flow = InstalledAppFlow.from_client_secrets_file(config.CLIENT_FILE, SCOPES)
    creds = flow.run_local_server(
        port=0,
        login_hint=ACCOUNT,
        access_type="offline",
        prompt="consent",  # always return a refresh token, even on re-runs
    )
    # The browser may pick whichever account it's signed in to (admin@, say).
    # Only keep a sign-in for mfyn@.
    used = signed_in_as(creds)
    if used.casefold() != ACCOUNT:
        raise SystemExit(
            f"That signed in as {used}, not {ACCOUNT}, so it wasn't saved. Run it again and choose "
            f"{ACCOUNT} (\"Use another account\"), or paste the link it prints into an Incognito window.")
    config.TOKEN_FILE.write_text(creds.to_json())
    return used


def signed_in_as(creds):
    """The Google account the sign-in belongs to."""
    from googleapiclient.discovery import build
    gmail = build("gmail", "v1", credentials=creds, cache_discovery=False)
    return gmail.users().getProfile(userId="me").execute()["emailAddress"]


def credentials(scopes=BASE_SCOPES):
    """The saved sign-in, if it covers `scopes`. Older sign-ins without the
    calendar keep working for everything else."""
    setup_hint = f"Run: python -m intake.acquire --setup {config.CLIENT_FILE}"
    if not config.TOKEN_FILE.exists():
        raise SystemExit(f"Not signed in to Google yet. {setup_hint}")
    granted = set(json.loads(config.TOKEN_FILE.read_text()).get("scopes") or [])
    if not set(scopes) <= granted:
        raise SystemExit(f"The saved Google sign-in is missing newer permissions. {setup_hint}")
    # Load it with everything it was granted, not just `scopes`: a refreshed
    # sign-in is saved again below, and must keep the calendar even when
    # Acquire (which doesn't need it) is the one refreshing it.
    creds = Credentials.from_authorized_user_file(config.TOKEN_FILE, sorted(granted))
    if not creds.valid:
        creds.refresh(Request())
        config.TOKEN_FILE.write_text(creds.to_json())
    return creds


def youtube_setup(client_file=None):
    """Sign in to YouTube as mfyn@ (MFYN's channel), separately from the
    main sign-in, and save the token. Returns the channel's title."""
    from googleapiclient.discovery import build
    config.APP_DIR.mkdir(parents=True, exist_ok=True)
    if client_file and str(client_file) != str(config.CLIENT_FILE):
        shutil.copyfile(client_file, config.CLIENT_FILE)
    if not config.CLIENT_FILE.exists():
        raise SystemExit(f"{config.CLIENT_FILE} isn't there. Run: python -m intake.playlist --setup <client JSON>")
    flow = InstalledAppFlow.from_client_secrets_file(config.CLIENT_FILE, [YOUTUBE])
    creds = flow.run_local_server(port=0, login_hint=ACCOUNT, access_type="offline", prompt="consent")
    channels = build("youtube", "v3", credentials=creds, cache_discovery=False).channels().list(
        part="snippet", mine=True).execute().get("items", [])
    if not channels:
        raise SystemExit("That Google account has no YouTube channel, so the sign-in wasn't saved. Sign in to "
                         "youtube.com as mfyn@, create the channel, then run this again.")
    config.YOUTUBE_TOKEN_FILE.write_text(creds.to_json())
    return channels[0]["snippet"]["title"]


def youtube_credentials():
    """The saved YouTube sign-in."""
    if not config.YOUTUBE_TOKEN_FILE.exists():
        raise SystemExit("Not signed in to YouTube yet. Run: python -m intake.playlist --setup")
    creds = Credentials.from_authorized_user_file(config.YOUTUBE_TOKEN_FILE, [YOUTUBE])
    if not creds.valid:
        creds.refresh(Request())
        config.YOUTUBE_TOKEN_FILE.write_text(creds.to_json())
    return creds
