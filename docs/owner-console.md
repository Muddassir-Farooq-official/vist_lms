# The owner console

One private website for **you only**, to see and run every institute on the server:

- **Institutes:** each one's status (up or down, version), active students and staff, last backup and restore test,
  disk, memory and HTTPS certificate, plus whatever needs attention.
- **Licence:** the plan, extra modules, end date, warning and grace days, read-only, and who to contact, applied at
  the institute at once.
- **Server:** "Back up now" and "Test-restore the newest backup" for any institute.
- **Alerts:** to your email and/or WhatsApp when an institute is down, a backup failed or is missing, a restore test
  failed, the disk is filling up, a certificate is running out, or a licence is ending.

It is a separate small app (`console/`) with its own database file, its own web address and its own sign-in. Your
password and a 6-digit code from an authenticator app are needed every time. It never touches an institute's database:
it talks to each institute's private API with that institute's own key, over the server's internal network.
nginx refuses that API from the internet.

Run every command **on the VPS as root**, in the SSH window. Never paste a password, a key or an `.env` file into a chat.

---

## What happens when a licence ends

| When | Who sees what |
|---|---|
| From *warn days* (15) before the end date | Administrators see a yellow bar: "The subscription ends on …", with your contact. |
| After the end date, for *grace days* (14) | Administrators see a bar saying the portal becomes read-only on that date. Everything still works. |
| After the grace days (or when you switch read-only on) | Everyone sees a red bar. **Read-only:** they can see, print and download everything, and export their full data (Backups page), but nothing can be changed. Signing in and out and notifications keep working. |
| You renew (new end date, or read-only off) | Everything works again within seconds. |

**Nothing is ever deleted.** Modules switched off by a plan disappear from the menus, and their pages and API are
refused; their data stays and comes back when the module is switched on again.

An institute with **no licence set** (every institute until you set one) behaves exactly as before: every module, no
end date.

---

## Step 1: a web address for the console

Choose a name such as `console.yourcompany.pk`. At your domain's DNS, add an **A record** pointing it to the server's
IP address (the same one the institutes use). Wait until `ping console.yourcompany.pk` shows that IP.

## Step 2: set it up (once)

```bash
bash /opt/vist-lms/scripts/server/sites.sh console-setup console.yourcompany.pk
```

1. **Owner username and password:** at least 12 characters. Use a password you use nowhere else and keep it in a
   password manager.
2. **Authenticator app:**
   - Install one on your phone if you don't have one: Google Authenticator, Microsoft Authenticator or 2FAS.
   - Scan the QR code shown, or type the key by hand.
   - Type `ADDED` when the app shows a 6-digit code for "Owner console".
3. The script starts the console, sets up nginx and HTTPS, and adds a nightly copy of the console's file (30 kept, in
   `/opt/lms-console/backups`).

Open `https://console.yourcompany.pk` and sign in with your username, password and the code from the app.

## Step 3: link each institute (once per institute)

For Vertex:

```bash
bash /opt/vist-lms/scripts/server/sites.sh console-link vertex
```

For every other institute, use its short name, e.g. `console-link fims`.

- **What it does:**
  - Gives the institute a secret key and stops nginx from passing the private API through from the internet.
  - Restarts that institute's web app, which takes a few seconds; anyone using it may need to reload the page.
  - Shows the **internal address** and the **key**, only this once.
- **In the console:** **Institutes → Add an institute**, then:
  - Fill in the name and short name.
  - Paste the internal address and the key.
  - Click **Check and add**.
  - Type `DONE` in the SSH window.

The console checks the key before saving. The institute then appears with its students, staff, backups and server
details.

## Step 4: plans

**Plans** has three to start with, which you can change or add to:

- **Basic:** the core, plus fees and accounts, the exams office, SMS and WhatsApp, and the parents' portal.
- **Standard:** Basic, plus HR and payroll, library, gate, quality and feedback, OBE, and store.
- **Full:** every module.

The core is always on: students, programs, courses, timetable, attendance, results, staff, announcements,
applications, tasks, calendar, settings and so on.

Saving a plan applies it **at once** to every institute on it.

## Step 5: each institute's licence

Open the institute, then **Licence & modules**:

- **Plan:** pick one, then tick any extra modules for this institute only.
- **Licence ends on:** the date their paid period ends.
- **Warn / grace days:** 15 and 14 by default.
- **Who to contact to renew:** e.g. "Call 0300-1234567". It's shown on their banners.
- **Read-only now:** for a serious payment problem, with a reason everyone sees.

**Save and apply** sends it to the institute straight away. If the institute can't be reached, nothing is saved, so
the console and the institute never disagree.

## Step 6: alerts

**Alerts**:

- **Email:** your SMTP server. For Gmail: `smtp.gmail.com`, port 587, STARTTLS, and an *app password*.
- **WhatsApp:** the same Meta Cloud API number and text template your institutes use (its body is just `{{1}}`), or a
  WhatsApp gateway link. Enter *your* number.
- **Test:** click **Send a test**.

Every 5 minutes every institute is checked:
- **New problems** are sent once.
- **Resolved:** a short "resolved" follows when one clears.
- **Down:** an institute that stops answering is reported only after the second check, so a restart doesn't wake you.

---

## Everyday

- **Renewing:** open the institute, change *Licence ends on*, then **Save and apply**.
- **Not paid after the grace days:** it goes read-only by itself. You don't need to do anything, and nothing is lost.
- **Selling a module:** tick it under extra modules, or move them to a bigger plan.
- **Before a risky change:** click **Back up now**. The server starts within a minute.
- **Once a month (it also runs by itself on the 1st):** click **Test-restore the newest backup**.

## If something goes wrong

- **Lost your phone (the code app):** on the server run `sites.sh console-password`. Choose a new password, answer `y`
  to move the code to a new app, and scan the new QR code. Everyone is signed out.
- **Forgot the password:** the same command.
- **The console is down:**
  - Check it with `docker compose -p lms-console -f /opt/vist-lms/docker-compose.console.yml --env-file /opt/lms-console/compose.env ps`.
  - Restart it with `sites.sh console-restart`.
  - The institutes keep working without it, with their current licence.
- **The console's file was lost:** restore a copy from `/opt/lms-console/backups/` into `/opt/lms-console/data/console.db`.
  Or just add the institutes again with `console-link`: **each institute keeps its own copy of its licence**, and the
  console takes it over when the institute is added.
- **"Remove from the console"** only removes it from your list. The institute keeps running with its current licence.
- **Every deploy** restarts the console with the new code. The deploy summary shows `Owner console: OK`.
