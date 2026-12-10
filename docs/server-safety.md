# Server safety: backups, firewall, new secrets

Run everything **on the VPS**, as root, from `/opt/vist-lms`, at a quiet hour (evening or early morning).
Do the steps **in order, one at a time**. Each step says what it will do, waits for you to type `YES`, and keeps a copy of `.env` in `backups/`.
If the app is not healthy afterwards, it puts everything back by itself.
None of these steps prints a password or a key.

```bash
ssh root@<your-server>
cd /opt/vist-lms
```

## The easy way: one guided command

```bash
sudo bash scripts/server/harden.sh all
```

It goes through every step below in a safe order: check, free disk space, Google Drive backups (first, so there is a
fresh off-server copy before anything changes), close the database port, new database password, new push keys, and
**last** the new JWT secret (signs everyone out once, so run `all` late at night, or type anything but YES at that step
and run `all` again later). Typing anything other than `YES` skips a step; running `all` again skips steps already done.
If a step fails it puts things back and the run stops.

Have ready: your Windows PC with rclone for the Google Drive token (step 2a, point 1), signed in with the
**institute's** Google account; pen and paper for the two backup passwords it shows once.

The sections below describe each step, and each one can still be run on its own.

---

## Step 1: See what is open now (changes nothing)

```bash
bash scripts/server/harden.sh check
```

The report shows:

- where the database is;
- whether port 5432 is open to the internet;
- whether the database is still called `vist_lms_test`;
- whether backups are set up.

Keep this output in case you need help later.

---

## Step 2: Nightly backups to Google Drive

> Running more than one institute on this server? Use `scripts/server/sites.sh backups-setup` instead ([multi-institute guide](multi-institute.md)): one backup account, an encrypted folder per institute, one nightly job for all.


### 2a. Install the Google Drive connection (once)

The backup uses **rclone** (it runs in Docker, so nothing is installed).
Google sign-in needs a browser, so the sign-in happens on **your Windows PC**.

1. **On your PC:** download rclone for Windows from https://rclone.org/downloads/ and unzip it. Open PowerShell in that folder and run:

   ```powershell
   .\rclone.exe authorize "drive"
   ```

   Sign in with the Google account that should hold the backups.
   PowerShell then prints a long token between `--->` and `<---`. Copy it, and **do not share it**.

2. **On the server:**

   ```bash
   mkdir -p /root/.config/rclone
   docker run --rm -it -v /root/.config/rclone:/config/rclone rclone/rclone:1.68 config
   ```

   Answer the questions like this:

   | Question | Answer |
   |---|---|
   | New remote | `n` |
   | name | `gdrive` |
   | Storage | `drive` (Google Drive) |
   | client_id / client_secret | press Enter (leave empty) |
   | scope | `1` (full access) |
   | service_account_file | Enter |
   | Edit advanced config | `n` |
   | Use web browser to automatically authenticate? | **`n`** |
   | config_token | paste the token from your PC |
   | Shared Drive | `n` |
   | Keep this remote | `y` |

3. **Make it encrypted (strongly recommended).** The backup contains student CNICs, phone numbers and fees.
   With encryption, Google (or anyone who opens the Drive folder) sees only scrambled files.

   Still inside `config`, add a second remote:

   | Question | Answer |
   |---|---|
   | New remote | `n` |
   | name | `vistbackup` |
   | Storage | `crypt` |
   | remote | `gdrive:VIST-LMS-backups` |
   | filename_encryption | `1` (standard) |
   | directory_name_encryption | `1` (true) |
   | Password | `y` and type your own long password, **or** `g` to generate one |
   | Salt password | `g` (generate) |

   Then choose `q` to quit.

   > **Write both passwords down and keep them somewhere safe off the server** (a password manager, or paper in the office safe).
   > Without them the backups **cannot be opened**, not even by you.

   If you skip encryption, add this line to `.env`: `BACKUP_REMOTE=gdrive:VIST-LMS-backups`.

### 2b. First backup by hand

```bash
bash scripts/server/backup.sh
```

The last line should read `Backup OK: database …M + files copied to vistbackup:`.

Then check that the copy on Drive can really be restored:

```bash
bash scripts/server/backup.sh verify
```

This should print `Verify OK: … restored into an empty database (N tables with data; M users, schema …)`.
The check really restores the copy: into a throwaway database server with no network, deleted afterwards.

### 2c. Every night at 2:30 AM Pakistan time

First check the server's time zone:

```bash
timedatectl | grep "Time zone"
```

Then open root's crontab:

```bash
crontab -e
```

Add **one** line, depending on the time zone you saw.

If the time zone is `Etc/UTC`:

```
30 21 * * * cd /opt/vist-lms && bash scripts/server/backup.sh >/dev/null 2>&1
```

If the time zone is `Asia/Karachi`:

```
30 2 * * * cd /opt/vist-lms && bash scripts/server/backup.sh >/dev/null 2>&1
```

### What you get

- **On Drive:** the last 14 nightly copies, plus 8 weekly copies (one each Sunday). Older copies are removed automatically.
- **On the server:** the last 3 copies in `backups/nightly/`.
- **On the admin dashboard,** under Background services: *Off-server backup – 5 h ago*.
  - If a backup fails, it shows the reason in red.
  - If no backup has run for 36 hours, it warns too.
- **Log:** `backups/backup.log`.

Once a month, run `bash scripts/server/backup.sh verify` to check that the newest backup can really be restored.

### Restoring (only if the database is lost)

Ask for help before restoring. The outline is:

1. Download a copy:

   ```bash
   docker run --rm -v /root/.config/rclone:/config/rclone -v $PWD/backups:/backups rclone/rclone:1.68 copy vistbackup:daily/<file>.dump /backups/
   ```

2. Restore it into an **empty** database with `pg_restore --no-owner --no-privileges -d <url> backups/<file>.dump`.
3. Copy the uploaded files back from `files/current` on the remote:

   ```bash
   docker run --rm -v /root/.config/rclone:/config/rclone -v $PWD/var/storage:/storage rclone/rclone:1.68 copy vistbackup:files/current /storage
   ```

   A file that was changed or deleted in the last 30 days is still in `files/changed/<date>/` if you need the older version.

---

## Step 3: Close the database port to the internet

```bash
bash scripts/server/harden.sh firewall
```

After this step:

- Only this server and the app's Docker containers can reach port 5432. Anyone else on the internet is blocked.
- The script restarts the app and checks that it is healthy. If it is not, the rule is removed straight away.
- The rule is applied again automatically after every reboot.

**Check from your PC** (PowerShell):

```powershell
Test-NetConnection <server-ip> -Port 5432
```

It should show `TcpTestSucceeded : False`.

**If you use pgAdmin from your PC,** connect through SSH. In pgAdmin, open the server's properties and set:

- **SSH Tunnel** tab: Use SSH tunneling = on, Tunnel host = your server, Username = root, plus your SSH password or key.
- **Connection** tab: Host = `127.0.0.1`.

If you really need direct access from a fixed office IP instead:

```bash
bash scripts/server/harden.sh firewall --allow-ip <office-ip>
```

To remove the rule:

```bash
bash scripts/server/harden.sh firewall-undo
```

---

## Step 4: New database password

The old password was pasted in a chat, so replace it:

```bash
bash scripts/server/harden.sh rotate-db-password
```

- The new password is only in `.env`. The app restarts, which takes about 20 seconds.
- pgAdmin needs the new password. Read it on the server with `grep DATABASE_URL_SYNC .env`.

---

## Step 5: New JWT secret

```bash
bash scripts/server/harden.sh rotate-jwt
```

- **Everyone is signed out once** and signs in again.
- The saved email (SMTP) password is re-encrypted, so email keeps working.

---

## Step 6: New push-notification keys

```bash
bash scripts/server/harden.sh rotate-vapid
```

Phones and browsers that had notifications on switch to the new key **by themselves** the next time the app is opened. Nobody has to do anything.

---

## Step 7: Rename the database (`vist_lms_test` to `vist_lms`)

```bash
bash scripts/server/harden.sh rename-db
```

- The app is **offline for about one minute**.
- A safety copy of the database is made first, in `backups/before-rename-….dump`.
- Close pgAdmin first: an open connection stops the rename. In that case nothing changes and the app starts again.
- This also fixes the deploy check: `deploy.sh` refuses database names containing `_test`.

---

## Afterwards

- Each step leaves a copy of the old `.env` as `backups/env-before-…`. When everything has worked for a few days, delete them:

  ```bash
  rm backups/env-before-*
  ```

- Run `bash scripts/server/harden.sh check` again. Everything should show **OK**.

---

## Two-step sign-in for administrators

After their password, administrators type a 6-digit code from an authenticator app (Google Authenticator or
Microsoft Authenticator) on their phone. The first time, the sign-in page shows a QR code to scan.

- **Lost or changed phone:** another administrator opens **Activity log → Security → Two-step sign-in** and clicks
  **Reset (lost phone)**. The person sets it up again at their next sign-in.
- **No other administrator can do it** (e.g. the only administrator lost their phone): on the server,

  ```bash
  cd /opt/vist-lms
  docker compose -f docker-compose.prod.yml exec app python scripts/reset_2fa.py <username>
  ```

- **Turn the requirement off for a while:** Settings → Sign-in security → "Administrators must use two-step sign-in".
  Everyone's set-up is kept for when it is turned back on.

Every set-up, wrong code and reset is in the activity log.

## Disk space

Where the space goes on a small install (measured on the VPS, Nov 2026): Docker build leftovers ~8 GB, the app image
~3.5 GB (face-recognition libraries), uploaded files ~420 MB, logs ~110 MB, database backups ~20 MB. The operating
system itself is several GB more.

**Once, now** (frees the ~8 GB of build leftovers and caps system logs at 200 MB; the app keeps running):

```
cd /opt/vist-lms && sudo bash scripts/server/harden.sh disk
```

**From now on, by itself:**
- every deploy clears the build leftovers after the new version is healthy;
- each container keeps at most 30 MB of logs (takes effect at the next deploy);
- new pictures are saved small: profile pictures at 600 px, pictures of documents at 1600 px, same format as uploaded.
  PDFs and Office files are stored as they are.

**Make the pictures already uploaded smaller** (once, after the deploy that brings this change):

```
cd /opt/vist-lms
mkdir -p var/storage-originals && chown 1000:1000 var/storage-originals
# look first: says how many pictures and how much it saves, changes nothing
docker compose -f docker-compose.prod.yml run --rm --no-deps -v ./var/storage-originals:/app/var/storage-originals app python scripts/shrink_stored_images.py
# do it
docker compose -f docker-compose.prod.yml run --rm --no-deps -v ./var/storage-originals:/app/var/storage-originals app python scripts/shrink_stored_images.py --apply
```

Open a few student pictures and document scans in the app. If they look fine: `rm -rf var/storage-originals`.
To undo instead: `cp -a var/storage-originals/<date>/. var/storage/`.
