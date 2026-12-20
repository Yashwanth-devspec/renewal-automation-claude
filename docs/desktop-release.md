# Desktop releases (Mac and Windows)

A GitHub commit is not a desktop update. The update checker reads the latest
published GitHub Release, not the tip of a branch.

## Publisher

On `redesign/renewal-dashboard`, include an edit to
`desktop/release-request.txt` in the tested release commit. The GitHub Actions
workflow **Publish desktop update** runs the updater tests, builds the
desktop package and publishes it. Pushes that do not change that file do
not publish a new desktop release. Check the workflow result before
asking the advisor to install.

### Manual alternative (one command after each tested GitHub push)

From the checked-out release branch, with Node/npm, Python and an authenticated
GitHub CLI:

```sh
python3 tools/build_windows_package.py --publish
```

The builder verifies HEAD matches the remote branch, creates the versioned
archive and SHA256.txt, uploads both to a draft release, and only then marks
the release as latest. The local, unstaged cloud/wrangler.toml is permitted
because the entire cloud folder is excluded from the desktop ZIP. Other
working-tree changes are rejected. Review the committed contents before
publishing, especially if the repository is public. Never commit customer
data, credentials, local settings or sessions.

A release installs the desktop frontend and Python backend only. Changes to
the Cloudflare Worker or its database still require their own reviewed
migration and deployment.

## Once, if Settings says "development copy"

The source checkout (e.g. Documents/starrenewals-voice) has no VERSION.txt.
Do not add one by hand; that would misidentify the installed code. Wait until
all local tasks finish, stop that source server (or restart your Mac), then
extract the published StarRenewals ZIP and run its Install.command on Mac
or Install.bat on Windows. On Mac use the normal desktop icon thereafter.
The launcher uses the same standard StarRenewals app data directory and
leaves the source checkout intact. If using a custom data directory, back it
up and check the installation paths before switching.

## Advisor use

1. Open the installed Star Renewals app.
2. Settings → Updates: save the existing read-only GitHub update key, if
   necessary. Press Check now.
3. Dashboard: choose Update now when it appears. Finish ongoing work first.
4. Confirm and keep the installer window open. When successful, the
   installed app restarts and opens the updated dashboard.
5. Verify Settings shows the new installed version.

Never use the development launcher to open the source copy after migrating.
No Git or Node commands are needed by the advisor for ordinary updates.

## Mac Python compatibility

The desktop app requires Python 3.10 or newer. The Mac installer checks both
the selected Python and any existing virtual environment. An incompatible
or broken environment is moved aside (not deleted) before a new one is
created. Customer data lives separately and is not part of that migration.
The installer waits for the launcher to report startup success or an error.
