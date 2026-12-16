# The owner console

One private website for **you only**, to see and run every institute on the server:

- **Institutes:** each one's status (up or down, version), active students and staff, last backup and restore test,
  disk, memory and HTTPS certificate, plus whatever needs attention.
- **Licence:** the plan, extra modules, end date, warning and grace days, read-only, and who to contact, applied at
  the institute at once.
- **Server:** "Back up now" and "Test-restore the newest backup" for any institute.
- **Updates:** each new version goes to your demo institute first and waits for you; you roll it out to everyone,
  put one institute back on its previous version, or hold one (e.g. during exams). A failing update is put back by itself.
- **Control:** per institute: set an administrator's password, download a complete backup package, restart or switch
  it off and on, see its recent errors, send its people a message, and see who signed in. **Server:** the whole server.
- **Usage:** how each institute uses its portal over the last 30 days (and the 30 before): changes and look-ups in each
  module, modules it pays for but doesn't use, locked modules people keep trying to open (a chance to sell them), and
  institutes going quiet (fewer sign-ins, less work recorded, no administrator for 14 days or more). Sign-ins a day for
  60 days and who signed in by role. Each institute counts this itself (no names, just numbers per module per day,
  kept 400 days); the console reads it about once an hour.
- **Notices → Message to institutes:** one message to every institute, to those on chosen plans, or to chosen ones: a
  bar for administrators or everyone for the days you choose, and a notification to their administrators. **Take down
  everywhere** removes it from all of them. (After every update each institute also tells its own administrators and
  principal, once, what changed, linking to What's new.)
- **Notices:** a payment notice on one or many institutes' portals: a bar at the top that nobody can close and, ticked,
  a box once after each sign-in. A different message for management (administrators, principal, HODs), every other
  staff portal, students and parents; leave a group empty and they see nothing. Ready-made wordings fill in the invoice,
  amount, due date and read-only date; administrators get a **View invoice** button. Choose when it starts and ends,
  take it down from the list, or let it come down by itself when the invoice is paid in full. The institute's
  administrators cannot remove it under Top bars.
- **Support:** problems your institutes' administrators report (System → Support in their portal), with screenshots.
  You are alerted for each new report or reply; you answer in the console and they are notified.
- **Videos:** how-to videos for every institute (unlisted YouTube links). Each institute's admins choose who sees each one.
- **Documents:** invoices, quotations and receipts for anyone, with your logo.
- **Setup progress:** how far each new institute has got (programs, terms, courses, staff, students, timetable, fees and
  more): a % on the Institutes table and the list of steps on its page. Their admins see the same list on their dashboard.
- **Billing:** what each institute pays you, invoices made by themselves, payments you record, and "Who owes me". A paid
  invoice moves the licence end date by itself.
- **Business:** money in by month (subscriptions and Documents), recurring revenue per month and per year, what is
  still to collect, renewals in the next 90 days, institutes at risk (overdue, read-only, not answering, nobody signing
  in), each plan's institutes and revenue, student growth, and every institute's revenue per student.
- **Uptime & trends:** each institute's uptime % this month, last month and month by month, its speed, and the last 30
  days day by day (on its page). **Server** shows the disk over 60 days and about when it would be full at that pace.
  The figures are kept every day from the 5-minute checks (for 3 years), so the graphs fill in from the day this was
  added. A check you start by hand is not counted. Only you see these.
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
| After the grace days (or when you switch read-only on) | Everyone sees a red bar. **Read-only:** they can see, print and download everything, but nothing can be changed (you can always make them a complete copy: Control → Complete backup package). Signing in and out and notifications keep working. |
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


**Easier: Add from this server.** On **Institutes**, click **Add from this server**: every portal on this server is
listed. Click **Link**; within a minute the server makes its key, restarts its web app for a few seconds and hands the
key to the console, which adds the institute. Nothing to copy, and the key is never shown. **Add with a key** (below)
is only for a portal on another server.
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

## Step 7: billing

**Billing → Your details on invoices** (once): your company name, phone, email, address, and **How to pay** (bank account
and IBAN, JazzCash / Easypaisa number). These appear on every invoice. Invoice numbers look like `INV-2026-0001`; you can
change the `INV` part.

Then on each institute's page, under **Billing**:

- **Agreed amount per period** and **How often** (monthly, every 3 or 6 months, yearly): the price you agreed with them.
- **Next period starts on:** the first day of the next period they pay for, e.g. the day after their licence ends now.
- **Make each period's invoice by itself:** the invoice is made **15 days** (you can change it) before the period starts and
  is due on the day it starts (at least 7 days after the invoice).
- **Billing contact:** email and/or WhatsApp number for invoices and reminders. Email and WhatsApp go out through the
  channels you set up under **Alerts**, so set those up first.

What happens to an invoice:

| When | What happens |
|---|---|
| It is made | The billing contact gets it by email/WhatsApp. The institute's administrators get a notification and a bar at the top of the portal with **View invoice** (to print or save as PDF). |
| 3 days before it is due | A reminder to the billing contact. |
| The day after it is due | It shows as **overdue** (red bar for their administrators). A reminder to the contact, and an alert to you. |
| Every 7 days after that | Another reminder, at most 4 in all. |
| You record it paid in full | The licence end date moves to the end of the period it paid for and is applied at the institute at once (if the institute can't be reached, it is sent again every 5 minutes). The bar disappears. |

- **Recording a payment:** click **Paid…** on the invoice, enter the amount, the day, how (bank, JazzCash, Easypaisa, cash,
  cheque) and the transaction ID. Part payments are fine. A payment cannot be more than what is still to pay.
- **Make an invoice** by hand for anything else (setup, training, data import). Give it a period only if it pays for a
  subscription period.
- **A mistake:** *undo* a payment (the licence end date is **not** moved back; change it under Licence if needed), or
  cancel an invoice that has no payments, with a reason.
- **Billing → Who owes me:** every institute, what is still to pay, what is overdue and for how many days, and what came in
  this month.
  The **Portal** column shows whether each portal is open or closed. An institute with an overdue invoice has **Close for
  non-payment**: a ready heading and message naming the overdue invoices (change them as you like), with the institute's
  administrators still allowed in to see and pay the invoice. Closed portals have **Reopen**. When you record a payment for an
  institute whose portal is closed, the console asks whether to reopen it now; it never reopens by itself.

The licence rules don't change: an unpaid institute is warned, has its grace days, then goes read-only by itself. Nothing is
ever deleted. An institute with invoices can't be removed from the console, so its billing history is kept.

## Step 8: safe updates

**What happens when you merge a pull request** (and approve the deploy in GitHub, as before):

1. The new version is built once and given a version name, e.g. `vist-lms:v1.78.0-9f3c2a1`.
2. **Your demo institutes get it first**: every demo made with `sites.sh add-demo`. To make another institute get updates
   early, run `sudo bash /opt/vist-lms/scripts/server/sites.sh early <name> on`; `off` turns it back.
   - Each one is backed up, migrated and restarted.
   - Then it is checked: the app is ready, the sign-in page opens, the API answers, the styles load.
3. **Then it waits for you.** You get an alert ("Update 1.78.0 is waiting for your approval"). **Updates** shows what
   changes since the version your institutes run. Open the demo, try it, then click **Roll out to everyone**.
4. **Everyone else gets it:** Vertex first (if Vertex fails, nothing else is touched), then each other institute, one at
   a time, each backed up first.

**If an institute fails its checks after the update, it is put back on its previous version by itself**, within about a
minute, and you get an alert.
- The database is kept. Updates only ever add to the database, and versions from now on work on a database a newer
  version has already updated.
- Putting back a version from before this change first steps its database back. That only removes what the newer
  version added.

**On the Updates page, for each institute:**

| Button | What it does |
|---|---|
| **Back to 1.77.0** | Puts it back on the version it ran before (type its short name to confirm). The database is kept. |
| **Hold** | Keeps it on its current version, e.g. during exams; "Roll out to everyone" skips it. Say why. |
| **Release** | Takes it off hold. |
| **Update to 1.78.0** | Updates just this one now (e.g. after releasing it). |

- **Timing:** each request is carried out by the server within a minute; **Your requests** shows the result, and
  **What happened** shows every update, rollback and hold.
- **Without the console:** the same from the server, as root.

```bash
bash /opt/vist-lms/scripts/server/sites.sh rollout status          # every institute's version
bash /opt/vist-lms/scripts/server/sites.sh rollout approve         # roll the waiting update out to everyone
bash /opt/vist-lms/scripts/server/sites.sh rollout rollback fims   # put one back
bash /opt/vist-lms/scripts/server/sites.sh rollout hold fims "Exams until 15 Dec"
bash /opt/vist-lms/scripts/server/sites.sh rollout release fims
```

- **No demo institute on the server:** every institute is updated straight away, as before, still with the automatic
  rollback. To get the waiting step, make a demo: `sites.sh add-demo demo "Demo College"`.
- **Old versions:** the server keeps the 3 newest versions, plus any version an institute runs or could go back to.

## Step 9: control over each institute

Open an institute (**Institutes** → its name) → **Control**. Everything you do here is also kept in that institute's
**Activity log** as "owner console".

| What | How |
|---|---|
| **Administrator password** | Pick the administrator, type the new password twice, then a **new** 6-digit code from your app. Tick **Sign them out everywhere** (recommended) and, if they lost their phone, **Also switch off their sign-in code app**. Nobody can see an existing password: you set a new one and give it to them yourself. |
| **Complete backup package** | **Prepare it**: within a few minutes the server makes one ZIP: a fresh copy of the database, every uploaded file, and `RESTORE.txt` (how to bring it back). Then type a new 6-digit code and **Download**. The file is kept on the server for 1 hour; each download link works once. It holds everyone's data: keep it on an encrypted drive (BitLocker). |
| **Restart** | Restarts that portal (a few seconds). Type its short name to confirm. |
| **Switch off / Switch on** | Off: nobody can use it, every record, file and backup is kept, and updates skip it. On: it starts again on the version it had. Vertex can't be switched off from here. |
| **Get recent errors** | Within a minute, the server collects that portal's warnings and errors from the last 24 hours (passwords and keys are blanked out). They appear under **Recent warnings and errors**. |
| **Message to the institute** | A bar at the top of their portal for **Administrators** or **Everyone**, for 1 day to 30 days, and (ticked) a notification to the administrators. **Take it down** removes it early. |
| **Product** | Which product the institute runs: the **University** edition, or the **School & College** edition (Playgroup to Class 12, Pakistani boards and Cambridge O / A Level, Inter colleges). It sets the institute type (classes and sections, school words, roll call and report cards for a school) and the institute's admin can no longer change it. Choose it when adding an institute, or on its page. Name both products under **Plans → Products**: the name shows on each institute's sign-in page and menu, and renaming reaches them at once. |
| **Close the portal with a message** | Everyone who opens the portal (every page, and the app on phones) sees your heading and message instead, e.g. "Closed for maintenance until 5 pm" or "Please contact us about your account". Tick **Administrators can still sign in** to let only the institute's administrators in. Nothing is deleted, backups and updates carry on, and **Reopen the portal** brings everyone back within seconds. It works for every institute, including Vertex (the server's own institute), which cannot be switched off the hard way. |
| **Admission bot** | **Off** or **On** for this institute. When on, the institute's admin can set up a chat for admission questions, call-back requests and full applications (Settings → Admission bot), shown on the sign-in page and on a public link. It answers only from what the institute makes public, never from student records. Shows how many applications and call-backs it has taken. |
| **Designs** | **Classic** or **New** for the sign-in page, the home pages and the menu, for this institute only. People see the change within a minute; switching back is just as quick and changes no records. Try a new design on the demo institute first, then turn it on for the others one by one. Classic designs are kept for about two months after a new one ships. |
| **Sign-ins & activity** | **Load**: how many signed in today and this week, failed sign-ins (and for which usernames), the latest sign-ins with their IP address, and the latest actions in the portal. |

Restart, switch off/on and errors go through the server's request folder, like **Updates**. They are carried out within a
minute, and **Updates → Your requests** shows the result.

**Server** (top menu): the server's disk, memory and load, and every portal on it, each with its version, how fast it
answers, its uploaded files, its HTTPS certificate and its last backup.

Institutes' own panels no longer have **Backups** or **Server health**: the server and backups are yours to look after.
Their administrators are no longer sent backup or server alerts; you get them in the console.

## Step 10: Documents (invoices, quotations, receipts)

**Documents** (top menu) makes invoices, quotations and receipts for anyone, not only your institutes. They carry your
company details and logo from **Billing → Your details on invoices**; add the logo there (PNG, JPG or WEBP, under 300 KB).

- **New invoice / quotation / receipt:** customer (remembered for next time: start typing the name), the date, the due date (invoice) or valid-until date (quotation), and lines with **quantity × unit price**. Then add a **discount** (an amount or a %) and **tax** (e.g. GST 16%). The totals update as you type. **Save and open** shows the page to print or save as PDF (Ctrl+P).
- **Invoice numbers** (`INV-2026-0001`) are one sequence with your subscription invoices in Billing, so they never clash. Quotations are `QUO-…` and receipts `RCT-…`.
- **Paid…** on an invoice: the amount, the day, how (bank, JazzCash, Easypaisa, cash, cheque, card) and the reference. The invoice then shows **Part paid** or **Paid** and the balance due. Tick **Make a receipt** to get the receipt at once.
- **Make invoice** on a quotation: the invoice is made from it, and the quotation shows **Accepted**.
- **Copy** makes a new one from an old one (same customer and lines, today's date). **Cancel** keeps it in the list, marked Cancelled, with your reason.
- **Statuses:** Unpaid, Part paid, Paid, Overdue (past its due date) for invoices; Open, Expired, Accepted for quotations; Received for receipts.

---

## Everyday

- **Renewing:** record the payment on its invoice (Billing): the licence moves by itself. Or open the institute, change
  *Licence ends on*, then **Save and apply**.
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
- **An update is stuck at "Waiting":** nothing reaches the real institutes until you roll it out. Merging another pull
  request replaces the waiting update with the newer one.
