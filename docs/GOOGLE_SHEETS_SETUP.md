# Google Sheets setup

Skip this page if you are happy with the local CSV + Markdown output in
`output/`. Follow it when you want rows to land in a real Google Sheet.

The script talks to Google Sheets through [`gspread`](https://docs.gspread.org/).
Two ways to authenticate; the service account is simpler and runs unattended.

## Option A - Service account (recommended)

1. **Create a Google Cloud project** (or reuse one):
   <https://console.cloud.google.com/projectcreate>
2. **Enable the Google Sheets API** for that project:
   <https://console.cloud.google.com/apis/library/sheets.googleapis.com>
3. **Create a service account**: IAM & Admin -> Service Accounts -> Create.
   No roles are needed for Sheets access; sharing the sheet is what grants it.
4. **Create a JSON key** for the service account (Keys -> Add key -> JSON) and
   save it as `credentials/service_account.json` in this repository
   (the folder is git-ignored).
5. **Create the spreadsheet** in Google Sheets (any name, for example
   `LinkedIn Post Plan`) and **share it with the service account email**
   (`...@<project>.iam.gserviceaccount.com`) as an Editor.
6. **Copy the spreadsheet ID** from the URL
   `https://docs.google.com/spreadsheets/d/<THIS PART>/edit` into
   `config/settings.json` -> `spreadsheet_id`.
7. Install the client library and create the tabs:

   ```bash
   python3 -m pip install -r requirements.txt
   python3 scripts/research_engine.py init-sheet
   python3 scripts/research_engine.py doctor
   ```

   `doctor` should now say `backend_selected: gspread`.

`init-sheet` is idempotent: it only writes headers into tabs that are empty
and creates tabs that do not exist. If you already have a sheet with the same
column layout (see [`SHEET_SCHEMA.md`](SHEET_SCHEMA.md)), set the tab names in
`settings.json` and skip `init-sheet`.

## Option B - OAuth as yourself

Use this when you cannot share the sheet with a service account (some
workspaces forbid sharing outside the organisation).

1. In the same Cloud project, configure the OAuth consent screen (External or
   Internal, add yourself as a test user) and create an **OAuth client ID** of
   type **Desktop app**.
2. Download the client JSON to `credentials/oauth_client.json`.
3. In `config/settings.json` set `"auth": "oauth"`.
4. Run any sheet command once, for example
   `python3 scripts/research_engine.py read-backlog`. A browser window
   asks you to sign in; the token is cached at `credentials/oauth_token.json`.

Note: company-managed Google accounts may block third-party OAuth apps that
request Sheets/Drive scopes. If sign-in is refused, make a personal copy of
the sheet under a personal Google account, or ask your admin.

## Checking it works

```bash
python3 scripts/research_engine.py read-backlog
python3 scripts/research_engine.py write-to-sheet --json-file templates/payload.example.json --dry-run
```

`--dry-run` runs the audit and shows the backend without writing anything.

## Quotas

The Sheets API allows 300 read and 300 write requests per minute per project.
One run of the agent uses about three requests. The writer retries
automatically with exponential backoff on HTTP 429/5xx.

## Rotating or revoking access

- Service account: delete the key in the Cloud console and remove the
  service account from the sheet's sharing list.
- OAuth: delete `credentials/oauth_token.json` and revoke the app at
  <https://myaccount.google.com/permissions>.
