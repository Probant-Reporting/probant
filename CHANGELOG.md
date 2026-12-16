# Release notes

Each version has the same three parts: `Highlights`, `For IT`, and `Security`. The newest version is first.

## 1.1.2 — 2026-12-15

### Highlights

- KPI sheet: changing a calculated KPI to an entered type now works in one save. The tool removes the formula. Before,
  the save was refused with a message in the formula block, which is hidden as soon as you choose another type, so
  nothing seemed to happen.
- Data entry: a row where you can enter a value above the level of the KPI, with no value entered there yet, is a
  total. It now shows only with **Display › Show calculated and consolidated KPIs**, like the other totals. A row with a
  value entered at this level always shows. The file to fill in for an import keeps these rows.
- If the storage of the files does not answer, the person sees a clear message and the tool saves nothing, not even
  in part (option below).
- New: **View as this person**, in the page of an account (**Administration › Accounts**). An administrator sees the
  tool exactly as another person of the space sees it: menus, organizations, KPIs, permissions. Nothing can be changed
  while viewing. A banner on every page and the name at the top right say whose view it is; **Back to my account**
  ends it. The log records the start and the end.
- Data entry panel: the value comes first, then the definition, which is lighter and in smaller text. The frameworks
  where the KPI appears are at the bottom, under **Appears in**.
- Filters with a list of choices: clicking the name of a choice now does the same as clicking its circle or its box.
  Before, it could close the list without choosing.

### For IT

- New option for a platform that starts the application from scratch at each deploy and does not keep `/data`: the
  uploaded files (evidence, logo, imports in progress, large exports) go to a private bucket of an S3-compatible
  storage. Variables `FILES_S3_BUCKET`, `FILES_S3_ENDPOINT`, `FILES_S3_REGION`, `FILES_S3_PREFIX`,
  `FILES_S3_ACCESS_KEY_ID`, `FILES_S3_SECRET_ACCESS_KEY`, `FILES_S3_ADDRESSING_STYLE`. Off by default; not in the
  all-in-one version. One bucket or one prefix per installation, never shared: the tool marks the prefix with the
  identifier of the installation and does not start on a prefix of another installation. The access key needs
  `s3:GetObject`, `s3:PutObject`, `s3:DeleteObject`, `s3:AbortMultipartUpload`, and `s3:ListBucket` on the prefix.
  `/sante/` answers 503 when the bucket does not answer. Installation guide, “Store the files in S3”.
- With this option, the backups go to the bucket too, under `<prefix>/backups/`: the archives of each space and of
  the account registry, the history of the restores, the mark of a restore in progress, the results of the night
  check. The archive format and its signature do not change; a backup made on disk restores into the bucket, and the
  reverse. A restore interrupted by a deploy is finished at the next start, as on disk. `backup --list` and
  `restore <name>` use the bucket. The external copy still works: it copies the archives from the bucket to its own
  destination.
- New section of the installation guide, “Install on a platform where the application is disposable”: PostgreSQL,
  fixed secret key, `FILES_S3_*`, several copies of the application, monitoring with `/sante/`.
- **Administration › Settings › Health** shows where the files and the backups are (folder, or bucket and prefix), and
  says so when the bucket does not answer.
- If you turn the option on while files are still in `/data/files`, the tool moves nothing: the start-up summary has a
  `WARNING` line with the number of files and what to do, and **Administration › Settings › Health** shows them. Copy
  them to the bucket with the same folders.
- Still in `/data` with this option: the key of the AI assistant (the administrator enters it again after a deploy),
  the signs of life of the background tasks (written again at each start), and temporary files.
- The count of failed sign-ins moves from `/data/sign-in-attempts/` to the database (shared account registry): it
  stays after a redeploy and all the copies of the application share it. One additive database migration
  (`espaces 0005`). You can delete the old `sign-in-attempts/` folder.

### Security

- Django 5.2.20 (security release of the long-term support line): fixes for SQL injection in some lookups with
  percent signs, cross-site scripting in `truncatechars_html`, cache poisoning, lists of the expert mode (`/admin/`), and
  GIS, which this tool does not use. `pip-audit` finds no other known vulnerability in the packages.
- The bucket stays private: the browser never receives an address of the bucket. Every file goes through the tool,
  with the same permissions and the same headers as on disk. The tool never overwrites a file. The log gives the cause
  of an error of the storage, never the secret key.
- The count of failed sign-ins (20 on one account, 15 minutes) now stays after a redeploy and is shared by all the
  copies of the application. Failures that arrive at the same instant can count as one, as before.

## 1.1.1 — 2026-11-26

### Highlights

- Restore a backup from another installation in the tool: after a change of server, after the loss of a server, or
  with a backup of the all-in-one version. On an empty installation, the setup wizard offers **Start from a backup**
  from step 2, after you create your account. On an installation in service, a space manager adds the `.zip` file in
  **Administration › Settings › Hosting**. Before, only IT could do it, from the command line.
- The confirmation page says that the tool cannot check such a file. It shows the name, the date, and the version that
  the file gives, what the backup replaces, what happens to each account, and the administrators of the backup. You
  select two boxes and enter `RESTORE`. The tool backs up the current state first.
- The person who restores keeps their password and stays an active administrator of the space. The other accounts of
  the backup have no password: give them a temporary password in **Administration › Accounts**. The page says it before
  and after the restore.
- The backup goes into the current space. The other spaces, the shared account registry, and the settings of the whole
  installation do not change.
- A backup counts as made by this installation only if its signature is valid and it names this installation and this
  space. A backup of another installation with the same secret key (server rebuilt with the same `DJANGO_SECRET_KEY`)
  goes through the same page as any backup from another installation, with all its checks.
- Accounts show the space managers. In **Administration › Accounts**, a **Space manager** label shows next to the
  role, and the account page explains the difference between an administrator and a space manager. A space manager can
  appoint another space manager there or on the Spaces page. Only an active administrator of the main space can be
  appointed. A space manager who is no longer an active administrator of the main space loses the role, after a
  confirmation. The tool never lets anyone deactivate, demote, delete, or block the last space manager who can act.
  Each change adds a line to the History.

### For IT

- No database migration, no new setting. The format of the backups does not change.
- The `restore` command keeps its options. One change: it now refuses an SQLite database with triggers, views, or
  calculated columns, or with another structure than the tool expects (columns, constraints, indexes, and foreign
  keys, as SQLite reads them), with or without `--unsigned`. The backups that
  the tool makes never have them. It is still the way to move the passwords with the backup of the shared registry
  (installation guide, “Rebuild a server from the external copy”).
- If a restore fails after the database was replaced, the tool goes back to the “before-restore” archive by itself,
  from the tool and from the command line, and says so; the assistant tokens (MCP) of the space are then lost. Without
  this archive (`--no-backup-before`, or a database that could not be read), the restore stays marked as interrupted:
  `/sante/` reports it, and IT restores an archive from the command line.
- A file added for such a restore stays in a hidden folder of the backups folder of the space (`.other-installation`).
  It is not in the list of backups, and the external copy does not copy it. The tool deletes it after the restore, or
  at a start one day later.
- The history of the restores (`restores.jsonl`) has two new fields for such a restore: `autre_installation` and
  `installation` (the name that the file gives).

### Security

- Only a space manager can restore a backup without a valid signature of this installation. Other administrators and
  all other roles are refused, also at the direct address. A backup made by this installation keeps the usual checks,
  for everyone.
- The tool does not trust the content of such a backup. It reads no password, no assistant token (MCP), no group and
  no permission from it: the rights of each account come from its role only. In JSON, it accepts only the data that a
  backup of the tool contains (in SQLite, an extra table of an earlier version is kept but never read). It turns off
  the automatic reminders, the AI assistant, and the assistants (MCP) of the space, and stops the background imports
  and exports that were waiting: an administrator turns them on again. The confirmation page and the
  restore read the same checked copy of the file, bound to it by its SHA-256 sum. The backup gives no right in another
  space, and never the role of space manager.
- The tool refuses such a backup, before any change, when one of its accounts has the number, the email, or the user
  name of another person who has an account in another space.
- The accounts that the backup replaces lose their sessions and their links with a company account: a number that
  another person takes again never opens them.

## 1.1.0 — 2026-11-25

### Highlights

**For the IT team of a large company**

- Two documents to send before the installation: what to prepare (`docs/it_request.md`, one page for IT) and a security
  overview with a filled-in security questionnaire (`docs/security_overview.md`). Both exist in French.
- Install with one command, from the published image, without Git:
  `curl -fsSL https://github.com/Probant-Reporting/probant/raw/main/get.sh | sudo sh`. On Debian or Ubuntu, if Docker
  is missing, the command offers to install it and waits for your yes.
- Check the server before you install: `get.sh --check` or `./install.sh --check` reads Docker, memory, disk, ports,
  domain name, network, and clock. It changes nothing. The installer runs the same check before a new installation.
- Each image is signed with cosign, without a key: the certificate names the workflow of the public repository and the
  tag. The SBOM of the image is attached to it as a signed attestation. The release has the SBOM and a report of the
  known vulnerabilities.
- Each release has a signed list of the SHA-256 sums of the installation files. `get.sh`, `update.sh`, and
  `auto-update.sh` check each file against it before they put it in place.
- Install and update without Internet access: `./install.sh --offline` and `./update.sh --offline` use the offline
  package of the release. It holds the image of the tool, the image of Caddy for HTTPS, and the files, with their sums.
  The package is signed.
- Company network: Caddy can serve the HTTPS certificate of your company (`--cert`, `--key`), without Let's Encrypt.
  The tool trusts the certificate authorities of your company for its outgoing connections (`--ca-cert`).
- Sign in with the company account, through OpenID Connect (Microsoft Entra ID, Google, Okta, Keycloak, and others). It
  is off by default: a space manager turns it on for the whole installation (`docs/single_sign_on.md`). The identity
  provider only proves who the person is. The accounts, roles, and assignments stay in the tool, which creates no
  account. When company sign-in is on, only the space managers keep their password, as rescue accounts, and a person
  who cannot sign in with a password cannot use an AI assistant (MCP).
- You can update from any published version directly: an automatic test updates a demo database from each published
  version to the new version, in one step, with SQLite and with PostgreSQL.

**For a small company without an IT team**

- Set up the email server in the tool, in **Administration › Settings › Hosting**, box **Emails**, then send a test
  email. If the test fails, the message gives the cause in plain words. The `SMTP_…` settings of `.env` still work.
- Email alerts about the health of the installation: a failed or late backup, a disk almost full, a stopped background
  task, failed emails, a failed external copy, an automatic update. One email when a problem appears, a reminder at most
  once a day, and one email when it is resolved. They are on from the start on a new installation. On an updated
  installation, they stay off until a space manager turns them on in **Administration › Settings › Health**.
- New lines on the page **Settings › Health**: a failed backup, a backup that cannot be read, a stopped background task,
  errors of the nightly data check, the certificate authorities that IT added, and the external copy. It also shows the
  automatic updates, and the demo data when demo accounts on a server still have the public password.
- Automatic updates, with going back. After a new installation with one command, they are on: every night, a timer of
  the server installs each new version, 3 days after its publication by default. It installs only an image with a
  verified signature, and backs up each space first. If the new version does not respond, it goes back to the previous
  version. In **Settings › Hosting**, a space manager chooses **Install it automatically**, **Notify only**, or
  **Off**. `./install.sh --auto-update on` or `off` sets up or removes the timer.
- External copy of the backups, set in the tool: to an S3-compatible storage or to an SFTP server, with a button that
  tests the destination. The tool copies each new backup of each space and of the shared account registry. By default,
  it deletes nothing at the destination. The installation guide tells how to rebuild a server from this copy alone.
- A new guide, “From the all-in-one version to a server” (`docs/from_pc_to_server.md`), moves the data of the
  all-in-one version (Windows, Mac) to a server.
- All-in-one version: it now creates its own secret key at its first start. After the update, each person signs in
  again once, and the page **Hosting** refuses the older backups. IT can still restore one with `restore --unsigned`.

**Corrections**

- A restore of the shared account registry on a new server with several spaces no longer stops on a space that has no
  tables yet.
- An installation without Git (for example, with a published image) now shows the commit of its image next to the
  version number.
- The rotation of the backups always keeps the “before-update” archives of the last update, in addition to the number
  of backups kept. You can go back to the previous version until the next update.
- `restore --shared` refuses an archive of the shared registry made by a newer version, before it changes anything,
  and tells you what to restore instead. After a restore, it lists the settings that it reset and that you must set
  again.
- `python manage.py backup` also backs up the shared account registry, once a day, as the background task does. An
  installation without background tasks (scheduled tasks of a managed hosting) now backs up its registry too.

### For IT

- Update with `./update.sh`, from any published version. The update backs up each space first, as before.
- New database migrations, applied at the start (nothing to do): `espaces` 0002 to 0004 and `connexion_entreprise`
  0001 in the shared registry, and `referentiel` 0023 in each space. They add tables and columns, and change no data.
- On an existing installation, these items stay off until a space manager turns them on in the tool: company sign-in,
  email alerts, automatic updates (choice **Off**), external copy (no destination), and the email server in the tool.
  For the automatic updates (published image only), IT also sets up the timer: `./install.sh --auto-update on`.
- New settings in `.env`: `HTTPS_CERTIFICATE` (the certificate of your company, set by `./install.sh --cert --key`),
  `COMPANY_SIGN_IN` (`off` turns company sign-in off for the whole installation), and `COMPANY_SIGN_IN_TIMEOUT`
  (5 seconds). Without Docker, `EXTRA_CA_CERTS` gives the certificate authorities of your company.
- `SMTP_HOST` keeps the priority: when it is set, the `SMTP_…` settings of `.env` apply, and the tool shows them
  read-only. `PUBLIC_URL` also gives the redirect URI of company sign-in and the link in the email alerts.
- A new folder `certificates/`, next to `.env`, holds the certificate of your company (`https/`, read by Caddy only)
  and your certificate authorities (`ca/`). The backups of the tool do not contain it. `install.sh` and `update.sh`
  keep an existing folder as it is, also one made by Docker as root. You need write access to it only to add a
  certificate. If this user cannot write there, the command tells you what to do.
- Managed hosting without workers: add `python manage.py backup --copy` to the scheduled tasks, every hour, when an
  external copy of the backups is set. For each additional space, also add `SPACE=<code> python manage.py backup`.
- Behind a strict firewall, also allow outgoing HTTPS (TCP 443) from the server to `objects.githubusercontent.com` and
  `release-assets.githubusercontent.com` (files attached to the releases), and to `tuf-repo-cdn.sigstore.dev` (to verify
  the signatures). With the automatic updates, the server opens these connections at night. To install Docker, the
  installer also needs `download.docker.com` and the package mirrors of the system.
- The tags of the public repository are written in lower case from this version: `v1.1.0`. The signature of an image
  names this tag (`…/image.yml@refs/tags/v1.1.0`). The tag of version 1.0.1 is `V1.0.1`.
- `get.sh` installs version 1.1.0 or later only: the releases of 1.0.0 and 1.0.1 have no list of sums. An installation
  of these versions updates with its `./update.sh`, as before.
- New Python packages in the image: PyJWT and cryptography (with cffi and pycparser) for company sign-in, and paramiko
  (with bcrypt, PyNaCl, and invoke) for the copy to an SFTP server. The all-in-one version does not have them. It has
  neither company sign-in nor the external copy.

### Security

- Only the space managers can change the settings that apply to the whole installation: email server, email alerts,
  automatic updates, and external copy of the backups.
- When company sign-in is turned on, a session opened earlier with a password ends at the next page if the person may
  no longer use a password.
- Every failed sign-in with a password gives the same message, whatever the cause.
- The tool refuses the addresses of cloud metadata services for the connections that are set in the tool: identity
  provider and external copy.
- Company sign-in uses the authorization code flow with PKCE (`S256`), a single-use `state`, and a `nonce`. The tool
  accepts only ID tokens with an asymmetric signature.
- The secrets saved in the tool (password of the email server, secrets of the external copy, client secret of company
  sign-in) are encrypted with a key derived from the secret key of the installation. The tool never shows them again.
- When you change the destination of a saved secret (email server, external copy, identity provider), the tool does not
  use the saved secret again: you enter it again, so it is never sent to another server.
- To save an email server with the security "None" and a password, you must confirm that the password is sent without
  encryption.
- The all-in-one version no longer uses a fixed secret key: each copy creates its own key.
- The automatic updates run on the server, not in the tool. The container of the tool never has access to Docker. It
  opens no connection to check for a new version.
- Each outgoing connection of the tool checks the certificate of the server. The tool never turns this check off.

## 1.0.1 — 2026-11-25

### Highlights

- All-in-one version (Windows, Mac): the window shows each step of the start (loading the program, the database, the
  demo data, starting the tool), with a line that moves: a bar with the share done, the elapsed time, and a turning
  sign. A slow first start no longer looks stuck. The browser opens when the tool is ready.
- All-in-one version, demo: the final message lists one demo account per role (`admin`, `validateur`, `contributeur`,
  `lecteur`, `auditeur`) with their shared password. Log out to try another account.

### For IT

- No migration, no new setting. Docker and Clever Cloud installations do not change.

### Security

- No change.

## 1.0.0 — 2026-11-23

First public version of Probant, a tool to collect indicators (KPIs) and to support audits. You configure it for any
department: sustainability, purchasing, human resources, quality, and others.

### Highlights

**Collect and track the data**

- Define your indicators once, in a catalogue. Arrange them in one or more frameworks, each with its own theme tree.
- Set the levels of your organisation (for example group, country, subsidiary, site), the units, the answer formats, and
  the reporting periods (year, half-year, quarter, month).
- Choose the reference currency of each space: the amounts of the library templates use it (for example $ instead of €). The tool converts no values.
- Answer formats: number, percentage, yes or no, list of choices, written text (Markdown), and table.
- Calculated KPIs use formulas. Totals, ratios, and averages update when the data changes.
- Contributors enter values and attach evidence (PDF, JPG, or PNG). They validate their entry. Validators and
  administrators track the completion rate and reopen a value when needed.
- Consistency checks, alerts, and rules between KPIs help you find a wrong figure before the year closes.
- Email reminders go to the people who still have values to enter. You write the template of the reminder.
- Close a reporting year, and reopen it when you must correct a figure. You choose whether to keep the figures of the time or to
  recalculate.

**Read and share**

- Visualisation with views, charts, and tables. Each person keeps personal views, and administrators share views with
  everyone.
- Import values and structure from Excel or CSV. Export tables, and files to fill in, to Excel.
- An import reads a number written as text in the language of the file: in a CSV file, the column separator tells it
  (";" with a decimal comma, "," with a decimal point); otherwise the header of the value column does (in English,
  "1,234" is 1234). Excel numbers are read as they are. The preview says how it read the numbers, flags a value such
  as "1,234", and rejects a text that is not a number in that language. The "Migrate a former system" wizard reads
  such numbers in the language of your screen.
- A figure imported for a calculated KPI of an open period becomes an overridden value only after you confirm it, and
  only if you have the right to override that value; the totals and formulas that use it update at once.
- When a period closes, a figure imported as is for a calculated KPI becomes its official figure, and the open periods
  that cite it (for example with `[ID@N-1]`) update at once. The figures of the closed period do not change.
- An audit file for administrators and auditors: one Excel file with, for each KPI and organisation, the value, who entered and
  validated it, the evidence, the alerts and their justifications, and the history of the changes. It only reads data.
- A closing certificate for each closed campaign, to print or to save as PDF, with a fingerprint of the figures. It only
  reads data. An auditor limited to some organisations gets a partial certificate, clearly marked, on those
  organisations only.
- A short guided tour at the first sign-in, a few hints for each role. It never blocks the screen.
- Five roles: administrator, validator, contributor, reader, and auditor. The reader and the auditor never write
  anything.
- A history of every change, and a history of sign-ins.

**Ready-made templates**

- A library of templates. This version includes the European Voluntary Standard (VS) in two modules: Basic (123 KPIs)
  and Comprehensive (65 KPIs), and a template for pay transparency (directive (EU) 2023/970, 45 KPIs).
- The revised European Sustainability Reporting Standards (ESRS, Delegated Regulation (EU) 2026/1563) as eleven
  templates, one for each standard (ESRS 2, E1 to E5, S1 to S4, G1): install ESRS 2 and the templates of your material
  topics. A KPI that two templates share is entered once. They are built from the text of the regulation. Their names
  (KPIs, themes, columns, list options, consistency rules) are available in Spanish, German, Italian, Dutch and
  Portuguese as well as English and French, and install in the language of the installation; the descriptions and instructions of all
  eleven templates are translated too (a description is shown in a language only when it is entirely translated).
  Native-speaker review is still to be done.
- Each template lists the documents it is based on: title, publisher, version, date of the document, and the day it was
  read. They show on the card of the template, before you install it, and on the page of the installed framework.
- Export the values of a reporting year into the official workbook of EFRAG for the Voluntary Standard.
- A Setup wizard builds a first framework in a few steps.

**For several teams and several languages**

- Spaces: several departments share one installation, and each space is separate from the others.
- The interface is available in seven languages: English, French, Spanish, German, Italian, Dutch, and Portuguese.
  A guide for each role is in the tool (Help icon), in the same seven languages. The German, Italian, Dutch, and
  Portuguese texts still need a review by native speakers.
- The demo (`load_demo`) follows the language of the installation and exists in the seven languages (`--language` chooses one).
  It also installs the eleven ESRS templates, without any value and in no campaign, so that you can see them in the library
  and in the settings.
- Each way to get the tool starts empty or with the demo. The all-in-one version asks at its first start: the demo, or
  an empty tool with the setup wizard. On a server or with managed hosting, the installation is empty, and the guide
  says how to load the demo for an evaluation.
- Accessibility follows WCAG 2.1 AA. The pages also work on a phone.

**Optional connections (off by default)**

- Assistants (MCP): an AI assistant that you already use can read and act in the tool with the rights of the person who
  connects it. Each person creates and revokes personal tokens in My account.
- AI assistant: an administrator can add the key of the organisation to get help explaining an alert, matching KPIs, and
  translating. Nothing is sent without this step. The names of organisations are never sent.

### For IT

- Install with Docker (`./install.sh`, then `./update.sh` for each update), or host on Clever Cloud. The guides are
  `docs/installation.md` and `docs/managed_hosting.md`.
- The database is SQLite or PostgreSQL. SQLite is enough for a small installation. Use PostgreSQL for more than about
  20 people who work at the same time.
- Evidence files and data are in one data folder. Back up this folder outside the server.
- The tool makes automatic backups, and one before each update. The update applies the database migrations at start.
  You can restore a backup from the tool or with `manage.py restore`.
- Monitor `/sante/`. The Settings › Health page shows the state of the installation.
- With PostgreSQL, the tool updates the planner statistics (`ANALYZE`) after a large load in one step: restore, library template, configuration file, data takeover.
- Email reminders need an SMTP account.
- The accounts are created and managed in the tool. There is no single sign-on.
- Settings that IT may change (for example the size limit of evidence files, 5 MB by default) are in
  `docs/installation.md`.
- Licence: AGPL-3.0-or-later (version 3 or any later version).

### Security

- Backups are signed with the secret of the installation. The tool refuses a backup that is not signed or that someone
  changed. IT can still restore a trusted archive with `restore --unsigned`.
- Files and folders that the tool creates are private to the account that runs it (`0600` and `0700`). In the Docker
  image, the program code is read-only for the tool.
- A content security policy applies to every page: no script and no style without a nonce, and no event handler in an
  attribute.
- Twenty failed sign-ins on one account, from any address, block it for 15 minutes. Changing the password asks for the
  old password, with a limit on the number of tries.
- Tokens of assistants are never in a backup. A restore or a change of password revokes them.
- To report a vulnerability, use GitHub's private vulnerability reporting. See `SECURITY.md`: the report is confirmed within 7 days, and
  you get an answer about the problem within 30 days.
