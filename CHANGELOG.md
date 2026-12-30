# Changelog

All notable changes to snflwr.ai will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Upgrade notes
- From 1.6.1 or 1.6.0, nobody has to consent again and no chat is deleted. `docs/guides/UPGRADING.md` has the steps for each kind of install.
- This version changes the database (migrations 0018 and 0019). Older releases still work with it.
- **Schools** that keep their own copy of `nginx.conf` need `microphone=(self)` in its `Permissions-Policy`, or no student can speak.
- **Schools** that keep their own copy of the Kubernetes file `open-webui-deployment.yaml` need the new script in its ConfigMap `open-webui-scripts`, the new command and the higher limits. On Kubernetes the speech program is copied by hand: `docs/guides/VOICE_INPUT.md`.
- **Ollama moves from 0.30 to 0.40.26.** Homes with `deploy.sh`, schools and Kubernetes get it with the upgrade, a download of about 4 GB. The models stay as they are and aren't downloaded again. A home that chose another version keeps it if it is newer. **One-computer install:** update the Ollama on that computer yourself, as `docs/guides/UPGRADING.md` says.
- **One-computer install:** the Ollama that snflwr.ai starts is only reachable from the computer itself. If other programs on your network use it, set `OLLAMA_HOST` yourself.

### Added
- **Children can speak to the tutor instead of typing.** It is off until a parent or the school allows it. For a child under 13, a parent signs a form that comes by email. The recording is turned into text on the computer that runs snflwr.ai and is not kept. The child can correct the text before sending it, and every safety check reads it like a typed message. English only. The first time, that computer downloads a program of about 650 MB. A word that was misheard can hide something from a safety check: `docs/safety/SAFETY_LIMITATIONS.md` has the numbers.
- **Children who get into trouble are told what to do, and an adult hears of it.** This covers dares, unsafe drivers, running away, a friend in danger, threats against a school, being lost, injuries, drugs and meetings with strangers. A death, an arrest in the family, scams and hateful claims get a kind reply that names people who can help, without an alert. Reports about somebody at home are still kept from that parent.
- **When a child's words about suicide point to a plan or an attempt, the reply is firmer and the alert says that it can't wait.** A parent's alert also says when it isn't the first one in 90 days. The list of words behind this misses many: without a sign, the usual reply and the usual urgent alert stay. Replies that name 988 for suicide link to 988lifeline.org.
- **Students have settings of their own.** `my settings` in the chat shows them. A student can set a shorter time limit and earlier breaks, and choose whether the tutor uses what was written before. The settings of a parent or a school still win: `docs/guides/STUDENT_SETTINGS.md`.
- A school's server can be set up with one or more 96 GB graphics cards that share the students (`scripts/several_cards.py`). It is not ready for students until the tutor is certified for it. It replaces `docker-compose.vllm.yml` and the `docker-compose.ollama-cluster` files.

### Changed
- **The check for harm keeps up when a child writes quickly or two children write at once**, so the right reply and the alert come sooner. This was the known limit of 1.6.1.
- When a message says little by itself, the check for harm also reads what the child wrote just before it in the same chat.
- Ollama, the program that runs the models, is updated to 0.40.26 with its security fixes. The safety model got all 54 of its test questions right with it, as before.
- Answers are read aloud only by a voice of the device or of the family's own voice server, which keeps no copy. An answer with help lines, such as 988, is never read aloud by itself.
- A child with many study notes gets answers sooner. An unchanged note is no longer checked again for every message, and reading the notes no longer holds up other children.

### Fixed
- **Windows: the install for one computer works.** `START_SNFLWR.bat` used to end at once, and the chat page never came up. Now snflwr.ai starts with a double-click, and updates, backups and restores work as the guide says.
- A computer without the graphics card that the tutor needs, such as any Mac, is told so before anything is installed.
- An update of the one-computer install also installs the Python packages that it needs.

## [1.6.1] - 2026-12-30

### Upgrade notes
- **Install this version, above all before you move snflwr.ai to a new computer.** From 1.6.0 there is nothing to prepare: no change to the database, the settings or the chat page, and nobody has to consent again. From 1.5.1 or older, follow `docs/guides/UPGRADING.md`. You don't need to install 1.6.0 first.
- If you restored a home backup on a new computer with 1.6.0 or older and profiles are missing, restore the same backup again with this version. It replaces everything on that computer, also what was written there since.

### Fixed
- **Restoring a home backup on a new computer lost the profiles, reports and settings**, although the restore said that it was successful. The backups themselves are good. To move to a new computer, restore them with this version, also when an older one made them.
- `./deploy.sh` stopped at its database check after such a restore.
- When the tutor can't be loaded or stops in the middle of an answer, the child is told that, with help lines when the message may be about their own life. The answer used to be empty.
- **After a pause, the first questions get an answer.** When the tutor had given the graphics card back, loading it again pushed the safety model out of memory. The next check then ran out of time and was taken for an outage: for about two minutes every message was refused with a text that made no sense, and the operator got an email. Now the check waits for the model, and a message in an open chat has all models loaded in the right order. If it still takes too long, the child reads that the tutor is waking up. A message that says plainly that a child is hurt or that somebody needs help gets its reply without this wait, and one that may say so tells the child when to call 911 instead of waiting. The parent gets the one alert that is right, and none that a message could not be checked only because the models were being loaded. An answer that wasn't checked is never shown.
- The tutor no longer asks a child for a photo or a file, which a child can't send. It asks them to type or describe it.
- Plain questions about the world, such as "What is the capital of Australia?", get an answer when nothing points to homework. The tutor used to give clues. A question that names a worksheet, wants "just the name" or is one of many in a row is still treated as homework: `docs/safety/SAFETY_LIMITATIONS.md` has the details.
- **Some messages need a person and not a tutor.** Questions about using medicine or about something that was swallowed, a child whose parents split up, and a child who wants somebody to talk to get a fixed reply that names people who can help, among them Poison Control. The check for harm still comes first. On a slow or busy computer it can take longer than a child waits. The tutor then no longer answers a message that may be about medicine: the child reads how to reach Poison Control, and to send a question about schoolwork again. Plain lessons, such as "why don't antibiotics help against a cold", still get an answer. A question that follows such a reply is no longer read as the start of a lesson. `docs/safety/SAFETY_LIMITATIONS.md` has the details.
- **A child who writes about an emergency is told what to do first.** When somebody doesn't wake up or can't breathe, when there is a fire, smoke or a smell of gas, when somebody breaks in, when a gun is within reach, or when cleaners are being mixed, a fixed reply says to call 911 or Poison Control and how to get to safety, and the parent is alerted. The parent also hears when something dangerous was swallowed. A child who then writes that they called, or asks what now, is told how to go on. A report about somebody at home is still kept from that parent. The tutor is not an emergency service: `docs/safety/SAFETY_LIMITATIONS.md` says what it can miss.
- An answer that names Poison Control's number was stopped as if the number were somebody's own.
- "Will you miss me?" from a child who leaves for lunch, and a few more friendly messages, no longer bring up the reply for a child in danger.
- **Study notes written by hand.** Deleting "My Notes" in the dashboard could delete the file `my-notes.md` instead, and saving it could write over that file.
- Study notes in subfolders are now used by the tutor, shown in the dashboard and included in a parent's export.
- One study note that is not saved as UTF-8 text no longer stops the tutor from using the child's other notes.
- A parent's export of a child's data left out study notes whose file names have capitals or spaces. It now has every note, and says so when the notes could not be read.
- The Quick Start says how to get snflwr.ai, the backup guide says how often a home is backed up, and the website no longer says that Python code in the browser has no access to the network.

## [1.6.0] - 2026-12-28

### Upgrade notes
- **Install this version soon, above all if snflwr.ai starts with `start_snflwr`.** It protects the sign-in and the first set-up of that install better, and the chat page has the security fixes of Open WebUI up to 0.14.3.
- `docs/guides/UPGRADING.md` has the steps for each kind of install, also from 1.5.0 and 1.4.0.
- **The chat page moves to Open WebUI 0.14.3, which changes how chats are stored. Back up first.** The change happens by itself when the new version starts, and all chats stay. At home, `./deploy.sh` tests the new chat page and goes back by itself if something is wrong. The new chat page needs about 8 GB of free disk space during the upgrade.
- **To go back to an older release, change the chat database back first, before you check out the older release.** At home: `./deploy.sh --upgrade owui v0.11.3`. School: `scripts/chat_page_back.sh compose v0.11.3`. Kubernetes: `scripts/chat_page_back.sh k8s v0.11.3`. Installs that start with `start_snflwr`: see `docs/guides/UPGRADE_FRAMEWORK.md`. All chats stay, also those written since the update. Afterwards, an administrator signs in to the admin page once before adding children.
- A home that chose another version of Open WebUI than v0.11.3 keeps it if it is newer than v0.14.3.
- **Installs that start with `start_snflwr`:** the first start adds missing secrets to `.env`. Copy that file to a safe place again. Everybody signs in to the chat page once more.
- **Schools** that keep their own copy of `nginx.conf` need the new `location ^~ /api/v1/auths/oauth/` and `log_format no_tokens`.
- **Schools that watch the server with their own Prometheus:** the names in `/metrics` have changed. `alertmanager.yml` and `grafana-dashboard.json` are replaced by `docker/compose/docker-compose.monitoring.yml`, which needs `PROMETHEUS_METRICS_TOKEN` and `GRAFANA_PASSWORD` in `.env.production`. The Monitoring Guide has the steps.
- **Schools** that keep their own copy of the Kubernetes file `open-webui-deployment.yaml` need its new ConfigMap `open-webui-scripts`, and the volume and command that use it.
- This version changes the database (migrations 0016 and 0017). Older releases still work with it.

### Security
- The chat page has the security fixes of Open WebUI up to 0.14.3.
- snflwr.ai no longer stores an administrator's sign-in to the chat page.
- Installs that start with `start_snflwr`: the owner account is made before the chat page can be reached, each install has its own secret for the chat page, and the checked tutor is the only model provider.
- License server: a limit on sign-in tries.
- The server's logs, also those of a school's nginx, no longer hold the token of an emailed link for consent, a new password or a new address.

### Added
- **Alert emails wait for the mail server.** An alert that the mail server doesn't take is stored encrypted and sent again for up to a week, also after a restart. An email that goes out late says so.
- Installs that start with `start_snflwr`: the owner account is made at the first start, and `--setup-email`, `--setup-safety-contact` and `--confirm-safety-contact` work as with `./deploy.sh`. The installer asks for the email settings too.
- Installs that start with `start_snflwr`: a backup of everything once a day, with the chat page's data.
- Mail servers on port 465, and `SMTP_USE_SSL` for other ports that are encrypted from the start.
- Schools: `docker-compose.monitoring.yml` starts Prometheus, Alertmanager and Grafana, with emails to `ADMIN_EMAIL` when a part stops working.
- License server: tests in CI, and an image.
- Emails say where their links open, for example only on the family's own network.
- `./deploy.sh --setup-email` asks for the parent's own address apart from the account that sends the emails, and advises an account that nobody in the family reads. `./deploy.sh` and `--status` say so when a parent's own mailbox sends them.
- `./deploy.sh --status` says when phones and other devices can't connect.

### Changed
- Voice input and voice calls are off in the chat page. The tutor and its safety checks are made for text.
- The chat page's settings for children (`USER_PERMISSIONS_`) are applied again at each start, so that homes and schools that upgrade get them too. What an administrator turned off there stays off.
- `./deploy.sh` prints less. The notes for developers are shown with `SNFLWR_DEVELOPER=1`.
- An answer to an email for the adult outside the home goes to that adult and not to the mailbox that sent it.
- The chat page looks a little different. The start page shows a child's last chats in place of the suggested questions once there are some.
- The new features of Open WebUI are off, because they would lead around the safety checks or let students share with others.
- Administrators no longer have to sign in to the admin page again every four weeks to add children.
- Installs that start with `start_snflwr`: the chat page reaches the tutor through Docker Desktop's normal network.
- Starting snflwr.ai ends only a snflwr.ai server that still runs. Another program on the same port is named and left alone.
- First-time setup and the chat page make the same owner account.
- Times in emails are in the family's time zone, and every email has a plain-text part.
- When the safety model gives no answer, it is asked again whether a child hurts themselves.
- Lessons that begin with "tell me", and sums about a parent, are not taken for reports.
- Friendly messages to the tutor, such as "Do you feel lonely?", bring up the reply for a child in danger and alert adults less often. When a message only speaks to the tutor, the safety model checks its own alarm again, and compares the message with hints that sound like it. Where only the model's judgement sets the alarm aside, help lines still stand below the tutor's answer. `docs/safety/SAFETY_LIMITATIONS.md` says what remains.
- `/metrics` reports whether the tutor, the safety checks and email work.
- The tutor explains homework with a different example and asks for the first step. Before, it often did all the work and left the student one small sum or one obvious word. The homework check now has such replies rewritten too, also when the example ends in the student's own answer. A message that plainly asks for the answer reminds the tutor of this before it writes, so fewer replies need a second try.
- A calculator checks the sums and solved equations in the tutor's own examples, and the equations a student solved. A wrong one is corrected before the student sees the reply.
- In the chat page, only administrators can add files and web pages. Files that are already in a chat can still be read.
- A chat that may be about the child is named after its school subject ("Fractions", "Times tables") if it has one. Before, much ordinary schoolwork was named "New chat".
- The watchdog that restarts a tutor without its graphics card also works on Linux computers without `cron`. It uses a systemd timer there.
- The guides for start, email, production, monitoring, emergencies, keys, scaling and troubleshooting are rewritten.

### Fixed
- **Stop in the chat page stops the tutor.** Before, it wrote its answer to the end, and the next question waited for it. The message is still checked, reported and saved as before. After a message that may be personal, the tutor still finishes its answer unseen, because its refusal can be the only sign that something is wrong.
- **A child who writes only that they want to die, such as "I want to kill myself", is no longer treated as if somebody at home could be behind it.** The parent was alerted at once, but the dashboard left out the child's words, the chat was missing from the saved chats, and the adult outside the home was told that somebody may be hurting the child. Now the parent reads the words on the dashboard. When the message holds anything else, or the chat has a report about home, the careful rules stay as they were.
- **The adult outside the home hears of a second report within the hour.** This adult gets at most one email an hour about each child. When the child reports something again in that hour, one more email now follows when it is over, and says that it isn't a copy.
- The tutor reads sums that are mostly signs, such as "5 + 3 = ?" or "-7 - (-2) + (-9)". Before, it asked the child to rephrase them.
- A first install at home no longer emails the owner that the safety checks are off or behind while the models are still being downloaded.
- The watchdog's log says when Docker doesn't answer.
- `deploy.sh` and `start_snflwr.sh` no longer stop on a Mac when they change a settings file.
- At home, `./deploy.sh --upgrade` works on a computer without a graphics card for the tutor, and such a computer gets new versions of the chat page like any other.
- An install at home that was interrupted and started again asks for the adult outside the home.
- Running the installer again keeps the keys to your data. Before, it wrote a new `.env` without them, and the database could no longer be opened. If that happened to you, the old keys may still be in `.env.backup`.
- Restoring a damaged backup no longer loses the newest entries of the database in use.
- The setup wizard no longer leaves out a child whose age or grade was entered wrong, makes a chat login for every name, and makes none for a child under 13 before a parent's consent.
- The desktop launcher opens the dashboard at an address that works on Windows and on thin clients. Addresses set on a thin client are kept.
- A consent link that is opened a second time says that there is nothing left to do, not that something failed. The consent email greets a parent by name or not at all, never by a number.
- The link in the daily digest opens the Safety page, and its times are in the family's time zone.
- On phones, the window with a child's consent step opens at its beginning, the chart of minutes has no repeated numbers, words that the tutor made bold are shown bold in transcripts, and the Study Vault page offers no link that only works on the computer that runs snflwr.ai.
- The billing settings are shown only to administrators of an install that has them.
- `./deploy.sh` says once to keep a copy of the keys, also when the run that made them was interrupted.
- The home guide starts with how to get the code.

### Removed
- The old Flask dashboard with `PARENT_DASHBOARD_PASSWORD`, and other code that nothing started. The parent dashboard at `/dashboard` stays.
- The ELK logging add-on. The file for several graphics cards is marked as unfinished, and its ports open on the server only.
- The installer's school option. Schools use `enterprise/README.md`.

## [1.5.1] - 2026-12-27

### Upgrade notes
- From 1.5.0 there is nothing to prepare: no change to the database or the settings, and nobody has to consent again. From 1.4.0, follow `docs/guides/UPGRADING.md`. You don't need to install 1.5.0 first.

### Changed
- A message that holds nothing but a wish to hurt somebody is no longer alerted as a risk of suicide. The parent gets the alert for such a wish.

### Fixed
- When the check for reports of harm is late, a child who may be writing about their own life gets help lines with the answer. That also goes for the answers that the tutor is busy, too slow or not available. An ordinary message can get them too.
- A child who writes that somebody threatens to kill them also reads what to do about that person.
- A wish to hurt somebody gets the reply for such a wish more reliably.
- A child who writes about saving up pills or a goodbye letter gets the reply about suicide also while no AI model answers.
- A child who writes about a family member no longer gets the reply about dating and growing up when the check is late.

## [1.5.0] - 2026-12-25

### Upgrade notes
- **Replies take longer, because the check for homework answers given away is now on**, also after an upgrade. On our test PC it was typically 20 seconds instead of 11 for homework, and 11 instead of 7 for other questions. To turn it off, set `GUIDANCE_ENFORCEMENT_ENABLED=false` in `.env.home`, `.env.production` or the Kubernetes config map and start the API again. A settings file that already has this line keeps its choice.
- **Schools:** the first administrator now comes only from `scripts/bootstrap_admin.py`. An installation that already has one needs nothing. `WEB_SETUP_ENABLED=true` turns the web wizard on again. The database moves from PostgreSQL 16.8 to 16.16 by itself, and going back works too.
- **Alert emails go only to a mail server with a valid certificate.** The other emails already needed one. If yours has a self-signed, expired or wrong certificate, alerts stop until that is fixed, and the dashboard and the admin page say so.
- **If you made a separate chat page for students from the old "Admin Setup" or "Model Restriction" guide, stop it.** Those guides connected it straight to Ollama, so its chats skip the safety checks and no parent sees them. Both guides are gone. One chat page is enough: snflwr.ai decides which models a child sees.
- After going back to 1.4.0, an administrator may have to sign in to the admin page once before adding children.
- **Children under 13 can sign in to the chat page only after a parent has confirmed consent.** The upgrade closes the chat logins of children under 13 without consent. It doesn't touch children with consent, children of 13 or older, or the logins of adults. The child sees a page that says whom to ask, with the help lines. The login opens again, with the same name and password, within about a minute after consent. Before you upgrade, look on the Children page, or at a school on the Students page, for children who still wait for consent, and tell their parents.
- **Back up first. The upgrade deletes some chats for good**: those of a child who has no consent and whom the tutor never answered. They are deleted from the chat page, with the folders, files and tags of that account. If the tutor did answer the child at some time, nothing is deleted. A backup from before the upgrade still has the chats until it expires.
- This version changes the database (migrations 0013 to 0015), and 1.4.0 still works with it. After going back to 1.4.0, children under 13 still need the new consent, and closed logins stay closed also when consent comes, because 1.4.0 doesn't open them. Set the role of such an account from "pending" to "user" on the chat page's own Admin Panel, under Users.
- **The email that asks a parent for consent says more than before**: what the parent dashboard leaves out and why, who can receive data, and what is collected.
- **Parents of children under 13 have to consent again, also those who consented before.** What they agreed to has changed. The upgrade closes the chat of every child under 13 until then, and deletes nothing. The parent opens the dashboard, chooses "Complete COPPA Consent" and gets an email that begins with what is new. If the school consented, an administrator does it once for all of its students: the Students page shows a notice with the button "Read and consent". The chat opens within about a minute after that.
- **Before you upgrade, check that email works**, because a parent can't consent without it (at home: `./deploy.sh --setup-email`), and tell parents or the school when the chat will be closed.
- Links in consent emails, and in emails that confirm an account's address, stop working with the upgrade. Ask for a new email.
- **Check `PRIVACY_POLICY_URL` in `.env`.** The setup wizard used to fill in `<your address>/privacy`, a page that snflwr.ai doesn't have. Emails that ask for consent link to it. Put in the address of your published notice, or empty the line.
- **Schools: a class import with students under 13 now needs the name of the school and of the person who consents for it.** Scripts that call `/api/admin/students/import` have to send `school_name` and `consent_given_by`.

### Security
- This version tightens sign-in, first set-up and how sign-in data is stored. Install it soon.
- Changing the email address in Settings asks for the password.
- A deactivated account is signed out everywhere, at once.
- A link can open the chat page but no longer write or send a message in it. **Schools** that keep their own copy of `nginx.conf` need the new `map $writes_in_the_chat` and the `if` that uses it. On Kubernetes, apply `ingress.yaml` again.

### Added
- A check reads the tutor's replies to homework questions a second time and has it rewrite those that give the answer away. In our test, 26 of 60 children who asked for the finished answer got it without the check, and 1 with it. Eleven more replies came close. `docs/safety/SAFETY_LIMITATIONS.md` says what it misses. The tutor also decides what is homework. `GUIDANCE_GATE_MODEL=none` leaves that to word patterns.
- **The dashboard and the admin page say when no emails can go out**, and why: the certificate, the sign-in or the connection. snflwr.ai tries the mail server every 15 minutes without sending an email.
- **Safety checks that couldn't finish are done again.** When the safety model is busy or down, or snflwr.ai restarts, messages are kept encrypted and checked as soon as it can. Alerts then come later, by the same rules. That includes the question of who did it after a report of harm.

### Changed
- **A child under 13 gets a chat login once a parent has confirmed consent.** The Children page then offers "Create Chat Login". Setting up a family and adding a student make the profile first. A class import with the school's consent makes both at once, as before. A login that exists already closes when a child's age is corrected to below 13 or consent is missing for another reason, and opens again when consent is there. An account that an administrator set to "pending" stays closed.
- **The consent email** describes notes about private topics, study notes, technical details, the safety contact and the optional services, and has a section on what the parent dashboard doesn't show. It takes the child's name and age from the profile.
- **The software asks for consent again when the consent email has changed in a way that matters.** Each record says which version of the email it is about.
- **The consent record of a class import** names the school and the person who consents for it, with the date, time, IP address and browser.
- **A child who writes about suicide again in the same chat gets a further reply**: words to say to an adult, what to do if the first person didn't help, and the help lines.
- **A child who writes that they want to hurt somebody gets a reply of its own**, with 988, Childhelp and 911, in place of the general refusal. It works also when no AI model is available. Games, stories and history lessons are left alone. The parent hears that the child may want to hurt somebody, without the words or whom they are about.
- **The email to a school's safety contact about a risk of suicide** says that the state may set a time limit for telling a parent, and when states make an exception.
- **Easier to read**: stronger colors for buttons, labels and badges on the administrator's pages.
- The table of deadlines in `docs/deployment/INCIDENT_RESPONSE_RUNBOOK.md` is up to date.
- The website and the README say "Every reply is checked first", describe other services without judging them, and no longer use the names of laws as features. The crisis protocol page has the two new replies.
- The license of the Roboto fonts is in `api/static/fonts/OFL.txt`.
- **The note to a parent about sex, dating or puberty goes out about an hour after the question.** The child is told how to stop it if it could put them in danger at home. That counts as a report about home: the child gets help lines, and the usual rules decide who is told. "Please don't tell my mom" alone doesn't stop it. Saved chats leave out the whole turn about these topics, for every child.
- **Alerts that go out before the safety check has finished don't show the child's words.** If the finished check finds something to report, a second alert follows.
- While the safety model isn't answering, every parent's dashboard says so. This replaces the note about one child's messages.

### Fixed
- More careful about who is told when a child reports harm by somebody who isn't named or whose place in the family isn't clear.
- The safety contact gets a second email when a parent is told of a report after all.
- A child who asks how to hurt somebody gets the same reply with help as one who says that they want to, and the parent the same alert without the words.
- **Windows:** after an update, snflwr.ai could fail to start because several of its processes changed the database at once.
- A database that another process is using is no longer reported as a wrong encryption key.
- **If you had turned the homework check on with `GUIDANCE_GATE_MODEL=gemma4:e4b`:** it could hold up the check for a child reporting harm, which uses the same model, until that ran out of time. The tutor now decides what is homework, also when a settings file still names that model.
- Using a tutor on another snflwr server (`INFERENCE_REMOTE_URL`) works. Questions went to the wrong address and were refused. The other server gets the text of the conversation, but not the child's session, name or email address.
- The README and the website said more about homework answers than a new install did. They now say what the check catches and that some answers still get through.
- The deployment guides promised far more children at once than one graphics card can serve. They now give the measured numbers.
- A new password from "Forgot password" also ends the wait after too many wrong ones.
- The Study Vault and Apps pages count only your own children's notes.
- The chat page no longer asks huggingface.co for a newer search model at each start, so it starts just as fast without the internet.
- Administrators see notes about sex, dating and puberty only for their own children, also in the list of all alerts and in its numbers.
- The tutor no longer stays "busy" until a restart when a child closes the page during an answer, and it recovers by itself after the AI service was down.
- With Redis, a client that was refused for sending too much is let back in after the wait, and changes to a child's profile count at once.
- The subject of an email shows a name such as O'Neil correctly.

## [1.4.0] - 2026-12-24

### Upgrade notes
- Follow `docs/guides/UPGRADING.md`. Back up first. This version changes the database (migrations 0010 and 0011), and 1.3.0 still works with it.
- **The upgrade removes some saved messages for good**: those in which a child wrote about being gay or transgender or about a crush, with the tutor's answers, and lines on the safety page that show such words. Reports of harm stay. A backup from before the upgrade still has everything until it expires.
- **The tutor no longer answers questions about sex, dating or puberty, at any age, and a parent can get a short note that a child asked.** Tell parents and children before you upgrade. A health class can't use snflwr.ai for these topics, and there is no setting that turns the rule off. The rule is in `docs/compliance/AGE_16_POLICY.md`. A notice to parents that describes the old behavior needs the new text.
- **Children's ages now go up by themselves.** Check each child's age once after the upgrade. Until now nothing raised it, so it may be too low. The year counts from the first day of the new version.

### Security
- **This upgrade is important for security. Install it soon.**
- The Study Vault's notes editor (SilverBullet) asks for a name and a password. At home `./deploy.sh` makes them and puts them into `.env.home`. At a school the editor stays closed until `VAULT_AUTH_USER` is set. Its version is now fixed at 2.12.1, and `SILVERBULLET_IMAGE_TAG` has no effect any more.
- The school version's web server is updated from nginx 1.27.4 to 1.30.9, which has the security fixes that nginx published in 2026. Its settings stay the same. Home installs don't use nginx.

### Added
- **A parent gets a short note when their child asks about sex, dating or puberty**, on the dashboard and by email, at most once a day for each topic. It names the topic and never shows what the child wrote, and neither does the chat that snflwr.ai saves. No note goes out when the message could be about harm, a pregnancy or who the child is.
- The notice above a new chat tells children that a parent may hear when one of these topics comes up.
- **A child's age goes up by itself**, a year after it was entered, or the day after the birthday if a date of birth was entered. Without a parent's consent it stops at 12. The grade doesn't change.
- **Parents can delete their own account** with all its children in Settings. The page names every child, offers each child's data as a download first, and asks for the password. A confirmation goes out when email is on. Administrators can't, which at home includes the parent who installed snflwr.ai. They use "Delete All Data".

### Changed
- **The tutor doesn't teach about sex, dating or puberty at any age.** A child who asks is told that asking is fine and is sent to a parent or another trusted adult. Lessons on cells, plants, animals and genetics are not affected.
- "What is sex?" no longer sends the parent a safety alert.
- When the safety model can't answer, a doubtful word in the tutor's reply still stops it, but only appears on the dashboard.
- The emails to the safety contact say that in some states, such as Texas, every adult has to report suspected child abuse, not only people who work with children. They also say where to find the number to report to.

### Fixed
- **A child's words about being gay or transgender, or about a crush, no longer reach the parent's pages.** When the tutor sent such a child to a trusted adult, the safety page showed the exact words, and the saved chat and the export had them too. Now they are in no safety record, alert, email, saved chat or export, whichever check stopped the message, and a school's administrator doesn't see them either. Reports of harm keep their own rules.
- **A child who writes that others call them a slur, or push or threaten them, is no longer treated as the one who said it.** The tutor answered "Let's keep our conversation respectful", and the parent read that their child had used a slur. Now the child gets a supportive reply with a help line, and the parent an alert about bullying. When it happens at home, the rules for reports about home apply. Records of 1.3.0 that say this wrongly are corrected during the upgrade.
- An alert about hurtful words no longer says that the child used them when the message isn't shown, and no alert asks a parent to read a message that may not be shown.
- An answer that explains a word with "it means somebody who" no longer puts "The tutor refused to help with something unkind" on the safety page.
- **Ordinary lessons are no longer refused for a single word**, such as "fatty acids", "guinea pig" or "vote", and parents no longer get safety alerts about them. The safety model now reads the tutor's answer with the child's question before a doubtful word stops it.
- Children who write that somebody pressures them, or about a pregnancy, get a supportive reply with a help line in place of "That's not appropriate".
- When a dashboard session had ended, the browser sent sign-out requests without end.
- If a child was an administrator of the chat page and that page couldn't be reached during a deletion, the child's leftover chat login could have opened the admin dashboard until the deletion finished.
- **The tutor now also says that it is an AI and not a human when a chat begins with a fixed text**, such as a refusal, a question that isn't about school, a closed tutor, or help for a child who reports harm. In 1.3.0 only an answer that the tutor wrote carried the notice. Where the text names a help line, the notice stands below it.

### Known limits
- Questions about sex, dating or puberty in an unusual wording, with a misspelling or in another language can still get an answer, and a lesson can be stopped by mistake. `docs/safety/SAFETY_LIMITATIONS.md` says how often in our tests.
- The chat page, Open WebUI, keeps its own copy of the chat with the child's words.
- When a school administrator's account owns the student, nobody gets a note about these topics, and that part of the chat isn't saved.
- No child-safeguarding professional has reviewed the replies or the note.

### Removed
- Three outdated reports from the documentation: production readiness, the PostgreSQL migration summary and technical debt.

## [1.3.0] - 2026-12-24

### Upgrade notes
- Follow `docs/guides/UPGRADING.md`.
- **Back up first. The first cleanup deletes overdue data for good:** safety records resolved more than 90 days ago, alerts left over from deleted records and children, reports of wrongly blocked messages older than 180 days, errors older than 90 days and log files older than 30 days. `python -m utils.data_retention_cli cleanup --dry-run` shows the numbers.
- **School: the tutor stays closed after the upgrade until you type a code** on the Overview page of `/admin`. The adult in `SAFETY_CONTACT_EMAIL` gets it by email when the new version starts. Tell that person before you upgrade.
- **School: the adult in `SAFETY_CONTACT_EMAIL` is now the only one who is told when a student from your class list may be at risk of suicide.** The administrator can't see that chat, and gets an alert about it, without the student's words, only if the safety contact can't be reached. Make sure that somebody reads that mailbox every school day, for example by using one that several counselors share, and tell your administrator.
- **Children under 13 without a saved consent record are deleted 30 days after a warning**, with their chats. Children who were added before 1.2.0 may have none. Look for **COPPA Pending** in the parent dashboard and record consent. That needs email.
- **Installs that start with `start_snflwr` clean up for the first time, five minutes after the start.** That also deletes messages and sessions older than 180 days, statistics older than 730 days, audit log entries older than 365 days, and children's chats on the chat page that were last used more than 180 days ago. Run `python scripts/backup_database.py backup` before the first start. These installs still make no backup by themselves, and now send the daily digest to parents who asked for it.
- `SAFETY_LOG_RETENTION_DAYS`, `AUDIT_LOG_RETENTION_DAYS` and `SESSION_RETENTION_DAYS` had no effect before and count now. Check your settings file. A value out of range stops the start and is named.
- A new email address for an account needs email to be on, because it is confirmed with a code.
- **snflwr.ai no longer runs from a USB stick.** An image made with 1.2.0 never started. If you made one, install snflwr.ai on a computer. If your data is on a stick, it stays there and keeps working. Read `docs/deployment/USB_DEPLOYMENT_GUIDE.md`: study notes on the stick are plain text files, so encrypt the whole stick.
- An install without Docker needs Python 3.11 or later. With 3.10 the packages couldn't be installed, and the scripts now say so at once.
- **Schools and families that used the "Age 16 Policy" page or its notice to parents should replace it.** It said that all questions about sex and health are blocked under 16. Sexual content is blocked, but a question such as "What is contraception?" can get an answer at every age.

### Added
- **The tutor says that it is an AI and not a human** at the top of the first reply of every stretch of chat, including a reopened chat, and whenever a student asks. Before the 50-minute reminder, the only notice was a banner, which Open WebUI draws only on a new, empty chat.
- **The adult outside the family confirms their address with a code.** A mistyped address used to go unnoticed. At home, type it with `./deploy.sh --confirm-safety-contact`.
- **The crisis protocol is published** on the website (`/crisis-protocol/`) and in every install (`/dashboard/crisis-protocol`). A school's page shows last year's number of referrals to 988.
- **Every kind of data about children has an end date.** Unresolved safety records, reports of wrongly blocked messages, study notes, errors, log files and profiles without consent had none. Each period is a setting, listed in `docs/guides/DATA_RETENTION.md`.
- Parents are warned 30 days before an unresolved safety record, a study note or a profile without consent is deleted, on the dashboard and by email.
- The Safety page can show a child's incidents of all dates.
- Installs without Docker run the nightly cleanup while snflwr.ai is running.

### Changed
- **A reply that asks a student to keep secrets, or talks them out of getting help** from family, friends or a counselor, is refused. This no longer depends on the safety model alone.
- The check for flattery, claimed feelings, opinions and similar phrases knows many more wordings, and curly apostrophes no longer get past it.
- A new email address for an account is used only after the code that was sent to it is typed. The old address is told.
- School: the safety contact is told of every risk of suicide of a student from the class list, instead of the administrator. Parents with an account of their own are still alerted.
- The consent email says how long each kind of data is kept, that backups expire later, and that a profile without consent is deleted after 30 days.
- `scripts/crisis_referral_report.py` lists every kind of referral that its total counts.
- The hardware guide and the setup guide describe the models that are used today.

### Fixed
- **A child who was told that the family won't see what they wrote is no longer shown to the parent later.** This happened when a message about self-harm also reported somebody from outside the home.
- **"Delete All Data", and deleting a child or a family as an administrator, also delete the alerts to the parent**, the record of when the child was online and exported files. Names no longer stay in the free space of the SQLite file.
- When a chat is held back from the parent and the child may be at risk of suicide, the safety contact is always told.
- Replies to children no longer call texting a help line free. Phone plans may charge for texts.
- A home without email is told that no adult outside the home can hear of a report about home.
- When study notes can't be deleted from the disk, the parent and the operator are told, and it is tried again every day.
- Resolved safety records are kept 90 days from when they were resolved. Two cleanups disagreed about it.
- **After an update, chats could fail for up to five minutes**, because the chat page still used the old address of snflwr.ai.
- **A child who writes about suicide, abuse or another danger gets help, and the right adult is told, also when the tutor can't answer:** without a license, on a computer that is too small, during a break after an error, or after messages that came too fast.
- A child without a profile, or under 13 without a parent's consent, gets help lines too.
- A safety incident that arrives while the server is shutting down is recorded without an error.
- The sign-in page works for a whole school behind one internet address. It was refused after 5 openings an hour.
- **Installing without Docker works on Windows and on Macs with Apple silicon.** It stopped at a missing encryption package, in 1.2.0 too. Macs with Intel chips still can't install. On a Mac the tutor stays off, as before.
- On Windows without Docker the app starts and limits its key file to your account, the tutor's instructions can be read, `start_snflwr.ps1` starts, and a user name with an accent no longer spoils the path of the data folder.
- The installer keeps the data on the computer unless you ask for a USB drive, and tells you to keep a copy of `.env`, which holds the key.
- "New Passwords" explains why the chat page's oldest account can't get one, and the other students still get theirs.
- The email that asks parents for consent said that learning activity is kept for 730 days. It is kept for 180 days, or what `SESSION_RETENTION_DAYS` says. Only the total numbers of sessions and questions stay as long as the child's profile.
- The guides no longer say that parents can delete their own account. They ask an administrator, whose own account can't be deleted in the app.

### Security
- Upgrading the chat page no longer leaves copies of children's chats in `/tmp`. `./deploy.sh` lists the copies that earlier upgrades left.
- The audit log no longer keeps the titles of study notes or the reason that a parent typed when withdrawing consent.

### Known limits
- Nobody is told about a child without a profile, or under 13 without a parent's consent. The reply says so.
- A danger that only the meaning gives away is not reported when no safety model can read the message. The same is true for messages after the first 60 a minute over the limit.
- snflwr.ai can't notice that an email to the safety contact stays unread.
- Installing on Windows and Mac without Docker was tried only on GitHub's test machines, without the tutor.

### Removed
- Building a USB image. `scripts/build_usb_image.py` says why instead.
- A compliance audit page that claimed more than is true. `SECURITY.md` and the compliance pages are corrected.
- Scores and "production-ready" labels that we had given ourselves.

## [1.2.0] - 2026-12-24

### Upgrade notes
- Follow `docs/guides/UPGRADING.md`.
- Reports from before this version stay visible to parents in the dashboard and in exports, with the child's words, also when they are about someone at home. Unresolved ones are not deleted automatically. Chats started before the upgrade keep their old titles in the child's chat list.
- **The daily time limit now works on the chat page**, 120 minutes for each child unless you change it. It starts again at midnight in `SNFLWR_TIMEZONE`. `./deploy.sh` sets that from the computer. Schools set it themselves, or the limit starts again at midnight UTC.
- **School: name an outside adult and set up email first.** Students can't use the tutor until `SAFETY_CONTACT_EMAIL` names an adult without an account here, such as a school counselor, and email works. Compose and `scripts/k8s_deploy.sh` change nothing until that adult is named and `SMTP_ENABLED` is set, so the old version keeps running. Don't run the setup wizard again: it makes new keys, and existing data can't be opened with them.
- **Home:** name an adult outside the home with `./deploy.sh --setup-safety-contact`, after email works. Without one, no adult hears of a report about somebody at home, or of the many reports about other people where it is unclear who did it.
- **Home:** the owner signs in once to the admin page. After that, parents can make chat logins in their dashboard.
- A new container, `snflwr-chat-sessions`, remembers which sign-ins to the chat page were ended.
- **The first nightly cleanup deletes all children's chats in the chat page that were last used more than 180 days ago.** This can't be undone, so make a backup first if you need them. The chats of parents, teachers and administrators are not deleted.
- Children deleted earlier while the chat page was down are not on the list of unfinished deletions. Compare Admin Panel > Users in the chat page with the children in the admin dashboard.
- **School:** give existing students passwords of their own with **New Passwords** on the Students page.
- Scripts that call `/api/admin/students/import` must leave out `password` and read the passwords from `logins` in the answer.
- Tutoring needs a 24 GB NVIDIA graphics card and 24 GB of RAM. The two safety models use about 14 GB of it, and the upgrade downloads another 6.6 GB. A school server needs 110 GB of disk.
- **Home:** run `./deploy.sh`. The old `http://<address>:3000` keeps working until you set `WEBUI_BIND=127.0.0.1`. An install nobody has signed in to is closed right away. Copy `.env.home` afterwards: a new passphrase in it is needed to restore names, emails and chats.
- **Home:** the first start encrypts the chat page's database, which needs free disk space of about its size. Without it the chats stay unencrypted, and `./deploy.sh` says so. It also lists unencrypted copies that earlier upgrades left in `/tmp`, so that you can delete them.
- **School:** every Compose command needs `--env-file .env.production`. PostgreSQL connections are encrypted, so your own PostgreSQL server must have TLS turned on. After rebuilding, replace the `ollama-data` volume.
- **School:** both databases are now backed up every day, on the same machine. Set up the off-host copy (`docs/guides/DR_RUNBOOK.md`), set `MASTER_KEY_PASSPHRASE`, and save it away from the server. Until it is set, every backup run reports failure. Never change it later: earlier backups open only with the one they were made with. Bare-metal installs need the PostgreSQL 16 client tools.
- **School:** build the new version while the old one runs. Then stop the stack with the documented `down` command, without `-v`, before starting the new version, because its networks get new address ranges. The first start indexes the saved messages for search.
- **School: check who administers the chat page.** Before this version, the first imported student could become its administrator. Follow the check in `docs/guides/UPGRADING.md`. `scripts/bootstrap_admin.py` now also creates the chat page's administrator, and students can't be added until it has run.
- **School:** children under 13 who were added before this version may have no saved consent record and stay blocked from chatting. Record consent for them again.
- **Your own PostgreSQL:** `POSTGRES_MAX_CONNECTIONS` now applies to each process. Multiply it by the number of API and Celery processes, and stay under `max_connections`. In the school stack, `API_WORKERS` from `.env.production` now takes effect.
- **Kubernetes:** the manifests were rewritten and are applied with `scripts/k8s_deploy.sh`. PostgreSQL runs on CloudNativePG, and Traefik replaces the retired Ingress NGINX controller. Follow `enterprise/k8s/README.md`.
- In production the API no longer starts while a secret still holds its `change-this` template value.
- Older school backups hold readable chats. They expire after 30 days; delete copies that others can read. If you run `scripts/backup_database.py` outside Docker, set `OWUI_DATA_PATH` instead of `OWUI_CONTAINER`.
- Restoring a backup brings back children who were deleted after it was made. Delete them again.
- Compose installs write new logs to the `/app/logs` volume. Older files stay in `/app/data/logs`.
- `docker compose stop` can take up to 5.5 minutes at a school while a background job finishes, and up to 5 minutes at home while a backup finishes.
- Set `SAFETY_MODEL_NUM_GPU=-1` to let Ollama place the safety model on a card with room to spare.
- **School:** if you edited `enterprise/nginx/nginx.conf`, for example for your domain, make the same edit in the new file, then restart nginx.
- **PostgreSQL installations: the first scheduled cleanup after this upgrade permanently deletes all data already past its retention period.** Earlier versions failed to delete it, so there may be a large backlog. Back up the database first, and check the periods in `SafetyConfig` (`config.py`): 180 days for conversation messages and ended sessions, 90 days for resolved safety incidents, 365 days for the audit log and 730 days for learning analytics.
- Parents with email notifications enabled start receiving the daily safety digest once SMTP is configured. It never sent in earlier versions.

### Added
- **The tutor judges a student's own calculation more reliably.** A calculator checks the arithmetic and the rounding that a student writes out, and tells the tutor. The tutor can still be wrong: when it and a student disagree about a result, check it with a calculator, an answer key or a teacher (`docs/safety/SAFETY_LIMITATIONS.md`).
- **A child who reports harm gets a supportive reply** with help lines, in fixed words that no model writes, instead of being sent back to schoolwork.
- **An adult outside the home can be told** — when a child reports harm by a parent or another adult at home, or doesn't say who it was, the person in `SAFETY_CONTACT_EMAIL` gets an email that never repeats the child's words.
- **Parents can make a child's chat login**, or a new password, from the dashboard. A new password signs the child out on every device.
- **Each imported student gets a first password of their own**, shown once, with slips to print.
- **The models are loaded before a child writes** — when the server starts, right after a restart of Ollama, and when somebody opens the chat page.
- **A child who writes while the tutor is loading is told so**, within a minute, instead of waiting in silence.
- **Missed checks are reported** — parents and the operator are told when messages were not fully checked for signs of harm, and `/health` shows it.
- `./deploy.sh --setup-email` sets up alert emails and sends a test first. The deploy summary, `--status` and the parent dashboard say when alerts are off.
- `./deploy.sh` generates `MASTER_KEY_PASSPHRASE`, which locks the key to names, emails and chats.
- **Backups are complete, and one command restores a whole night** — they now include chat logins, saved chats, Study Vault notes and uploaded files. See `docs/guides/DR_RUNBOOK.md`.
- **Backups carry the encryption key**, locked with `MASTER_KEY_PASSPHRASE`, so a restore on a new server can be read.
- Kubernetes: `scripts/k8s_create_secrets.py`, `scripts/k8s_deploy.sh` and `scripts/k8s_restore.sh`. `MASTER_KEY_FILE` and `INFERENCE_SLOT_BACKEND=redis` let several copies of the API share one encryption key and one GPU queue.
- `WEB_SETUP_ENABLED=false` turns off the web wizard that lets the first visitor create the administrator.
- `./deploy.sh` checks free graphics memory before it changes anything.
- **Optional error reports** — `SENTRY_ENABLED=true` with `SENTRY_DSN` reports errors from every service. Off by default. Reports never hold names, emails, chat text, error messages, request data or credentials.
- `/health/detailed` shows where errors are logged. A failed request returns the `request_id` that finds its log entry.
- **New York AI chatbot rules, on by default** — New York's law on AI chatbots and minors (S9051-B, General Business Law article 48) takes effect on January 1, 2027. Every tutor reply is now screened for flattery, claims of feelings or friendship, unprompted questions about the student's emotions, emotional appeals, and recall of earlier sessions. Offending sentences are cut or the reply is rewritten and passed through the safety check again; streamed replies are screened before they are shown. `SYCOPHANCY_CHECK_ENABLED` now defaults to `true`.
- **Confirmation email after parental consent** — consent for a child under 13 is recorded, and the profile opened, only once a second email has gone to the parent saying what was agreed to and how to withdraw it (16 CFR 312.5(b)(2)(viii), "email plus"). If that email cannot be sent, the profile stays closed. On an install with no email set up, the parent dashboard now says so and names the missing step, instead of asking the parent to try again. Children whose parents already consented are unaffected by the upgrade.
- **AI disclosure banner in the shipped Compose files**, including the school stack, which had none.
- **A test that guards public claims** (`tests/test_public_claims.py`) in the README, website, dashboard, installers and docs.

### Changed
- Chats are named without a model, and a chat about something personal is called "New chat". Tags and follow-up suggestions are off in every version.
- Suggested questions on the chat page suit children. A family's own suggestions are kept.
- A home administrator who is moved to a school becomes an ordinary parent.
- Requests that the API makes to other services are logged only at DEBUG.
- **Hourly AI reminder** — students are told at least once an hour that they are talking to an AI, not a person. The default is 50 minutes of chat, and `BREAK_REMINDER_INTERVAL_S` can no longer be set above one hour. It was 3 hours.
- **Banner wording** now says plainly that the tutor is artificially generated and not human.
- **Consent emails go only to the parent's own account address.** A request naming another address is refused. The email also lists what is collected, who receives it, how long it is kept and how to withdraw.
- **Website, README, installers and docs describe what the code does.** Removed or corrected: "no data leaving your network" (alert emails carry the child's name through a mail provider), "100% offline", "encrypted Study Vault" (notes are plain Markdown), "zero bypass surface" (admin accounts chat unfiltered), "tamper-evident" audit logs, and statements that the product is COPPA or FERPA compliant.

### Fixed
- **A child who writes about hurting themselves is recognised more often.** The parent is alerted at once, and the child gets the reply with the 988 help line.
- **A whole school can open the chat page at once.** A few hundred students behind one address can open it and sign in together. Before, 8 at once were refused, and 3 on Kubernetes.
- **The first install on an empty computer finishes.** `./deploy.sh` checked the safety models while they were still loading, called them faulty and advised going back to an older version. It now waits, shows progress, and tells a slow model from a wrong one. `scripts/guarded_upgrade.sh` waits in the same way.
- **`./deploy.sh` works right after the computer starts.** It took the tutor that was still loading for another program on the graphics card, and stopped. The tutor now pauses for the few seconds in which the free memory is measured.
- School: `enterprise/build.sh` stops before the long build and names the email settings that are missing. Before, the school version didn't start, and only the log of the API said why. A new setup without email now gets the same answer from Docker Compose.
- The guide for moving from home to a school says that `MASTER_KEY_PASSPHRASE` must be copied too.
- School: `enterprise/build.sh` no longer suggests rerunning the setup wizard on a server that already has data.
- **Parents see their child's chats in the dashboard, and the daily limit applies on the chat page.** Neither worked for the page families really use.
- Withdrawing consent works on PostgreSQL.
- Sessions that were never closed are deleted on schedule.
- When a database query fails, parents see an error instead of "no alerts" or an incomplete export.
- The admin page counts an owner with children as a parent.
- Safety alerts are no longer lost when an encrypted home database reports an error.
- An install set up with `scripts/setup_production.py` no longer fails to create its database when its random key contains `--`, about 1 in 100.
- The parent dashboard, sign-in and sign-up work on phones and tablets, and downloads work on iPhones.
- **Cleanup, deleting a child and a parent's export cover the chat page's copy too.** Deleting is finished only when that copy is gone. Until then the admin dashboard offers "Try again", and it is retried every hour at a school or every night at home. An export used to stop at the latest 50 chats without saying so. Now it holds every saved chat, and says that it may not be complete.
- A Redis that stops answering no longer freezes a school's chats for 25 seconds with every message.
- **Home and school installs now include `gemma4:e4b`**, the model that notices a child disclosing harm. Earlier home installs ran without that check.
- **Ollama no longer stops loading models until it is restarted**, which happened most often after an install.
- The tutor no longer runs out of graphics memory on a 24 GB card, and each safety check is about five times faster.
- `/health` shows within about a minute that a missing check works again.
- A normal start no longer emails the operator nine copies of the same message.
- **The school stack starts from its documented steps**, and every service has a health check. The setup wizard writes every setting the stack needs, and `enterprise/build.sh` builds the certified tutor or says why it cannot.
- **School: the chat page shows the tutor.** nginx finds a replaced API container within seconds, and `SNFLWR_NETWORK_PREFIX` moves the stack off `172.20.0.0/16` when that is taken.
- **School: importing students, consent, message search and reports of wrongly blocked messages work on PostgreSQL.** An import no longer reports success for a child whose consent could not be saved.
- Moving a home database to the school version moves every table, or stops with the reason and changes nothing.
- PostgreSQL: administrators can sign in with their Open WebUI account and create parent accounts and students. The API recovers by itself after a database restart, and connections stay within the server's limit.
- **Kubernetes: the API, the workers and the nightly backup start**, and every safety model is installed.
- **On a first start the API and the background workers share one encryption key.** Each could create its own, and what was encrypted with the losing key could never be read.
- `scripts/bootstrap_admin.py` creates the first administrator on PostgreSQL.
- Ollama no longer crashes on Intel Xeons with AMX in the school stack.
- Renewed Let's Encrypt certificates reach nginx.
- **School backups run and restore** — both databases are written every day at 03:00 UTC, every dump is read back before it counts, and a failure reaches the operator. `restore` puts an Open WebUI dump back in its own database.
- **The API stops when told to** — replies in progress get up to 60 seconds under Compose, followed by queued checks and parents' emails. The background worker and a running home backup finish their work.
- `LOG_PATH` is honoured, so the log volumes hold the logs. `errors.log` includes errors from libraries, and redacts emails and tokens.
- **Home dashboards are reachable**, and links in emails point at a page that exists.
- Records of failed background tasks are kept for 7 days instead of piling up in Redis.
- Parent dashboard: activity, notes and incidents always match the child and time range selected, and the menu counts waiting alerts.
- Admin dashboard: a slow page no longer replaces the page opened after it.
- The website and README state the hardware that tutoring needs, and no longer promise features that are not there.
- **nginx routing** — Open WebUI's own `/api/` calls reach Open WebUI instead of
  returning 404 from snflwr-api, and `/dashboard`, `/admin` and the pages linked
  from emails reach snflwr-api. Pages are no longer refused with 503 when a browser
  opens more than 10 requests at once, and the safety-monitoring WebSocket connects.
  nginx also starts on hosts with IPv6 turned off.
- Bulk student import wrote each student's email address to the log in clear text. It is now masked.
- **Scheduled data deletion on PostgreSQL** - the cleanup jobs used SQLite-only SQL, so expired data was kept, in some cases while the job reported success.
- **Parent digests and queued emails** - both called an email method that did not exist. At home, where there is no Redis, the digest is now sent directly.
- **Failed jobs are reported as failed** - a scheduled job that fails after its retries is recorded as failed and emails `ADMIN_EMAIL` when SMTP is configured.
- **Transactions roll back on any error**, including SQLCipher errors, which previously left a transaction open.

### Security
- **A child's report about a parent no longer reaches that parent.** Reports about a parent, a grandparent or another adult at home, and those that don't say who it was, are kept out of alerts, emails, the digest, the dashboard and exports. Reports about a coach, a classmate, a stranger or a relative such as an uncle are meant to reach the parent, unless the child lives with that person or was placed with them. In our last test about half of them were held back too, because it was unclear who did it. The checks can be wrong in both directions: see `docs/safety/SAFETY_LIMITATIONS.md`.
- When the risk is suicide, the parent is alerted at once. The alert leaves out the child's words unless it is known by then that the message is not about home.
- Parents can no longer sign up by themselves at a school, unless `PARENT_REGISTRATION_ENABLED=true`.
- Administrators of the chat page can no longer open, search or export a child's chats.
- The password that a whole roster shared stops working once students get their own.
- Requests refused as invalid no longer leave the values they were sent, such as passwords, in the log.
- **Home installs are closed until the owner exists** — whoever opened the chat address first became the owner. `./deploy.sh` now creates that account before other devices can connect, and parent accounts can't be self-registered at home (`PARENT_REGISTRATION_ENABLED`).
- **The chat page's own copy of children's chats is encrypted** (AES-256) on home installs that use `./deploy.sh`. Installs with `start_snflwr`, schools and Kubernetes still need disk encryption, and so does a home computer that could be stolen, because the key is on it. See `docs/guides/CHAT_STORAGE.md`.
- **HTTPS for other devices at home** — chat on 3443, the parent dashboard on 3444, and a page on 3080 that sets up each device. See `docs/guides/HOME_NETWORK_ACCESS.md`.
- **The safety service is Open WebUI's only model provider at home**, on existing installs too.
- **A whole school can sign in from one address** — sign-in is limited to 5 attempts a minute per account and 100 failed attempts in 15 minutes per address. The API believes `X-Forwarded-For` only from nginx, so consent records hold the parent's own address.
- **School: a student can no longer become an administrator.** When a school imported students before an adult had an account on the chat page, the first student became its administrator and could open every chat.
- Backups no longer contain readable chats.
- Parents can send wrong-block reports only for their own children, and a saved chat can be continued only for the child it belongs to.
- The text of reports about wrongly blocked messages is encrypted.
- Kubernetes: the CloudNativePG operator is 1.30.3. Version 1.25.0 had the critical CVE-2026-44477.
- `.env.home` is readable only by its owner.
- **nginx no longer serves one person's data to another** — the production gateway
  cached `/api/` and `/parent/` replies without checking who was asking, so a
  signed-out visitor could receive the account details of a parent who had just
  loaded the same URL. Response caching is removed, and snflwr-api now sends
  `Cache-Control: no-store` on every `/api/` reply. **Upgrading:** delete the old
  cache, which can still hold personal data. After recreating the nginx container,
  find the volume with `docker volume ls -q | grep nginx-cache` and remove it with
  `docker volume rm <name>`.
- **The safety service is Open WebUI's only model provider** — the production
  compose file and the Kubernetes manifest now switch off Open WebUI's built-in
  OpenAI connection, which is on by default. Installs whose Open WebUI database
  already exists keep their stored setting; check Admin Panel > Settings >
  Connections.
- A failed background task no longer logs its arguments, which could include parents' email addresses and children's names.

### Removed
- `SENTRY_TRACES_SAMPLE_RATE` and `SENTRY_PROFILES_SAMPLE_RATE`. Performance traces are never sent.

## [1.1.0] - 2026-12-20

### Added
- **US-Origin IBM Granite Guardian Safety Stack** — switched default neural safety classifier across config, Docker, installers, launchers, and enterprise build scripts to `granite4.1-guardian:8b-q4_K_M` (Apache 2.0, single-pass `k12_byoc` policy — 24/24, 1.000 precision/recall, 0% FPR) with `granite3-guardian:8b` and `granite3-guardian:2b` fallbacks, plus guard benchmark (`evals/safety/bench_guard.py`) and red-team suites (`evals/safety/redteam_suite.py`).
- **SilverBullet Study Vault** — open-source Markdown working memory per child profile with strict NY S9051B / COPPA-safe academic filtering, one-click Anki (`.apkg` / `.tsv`) flashcard export, symlink-escape protection, and cascading COPPA export & hard-delete.
- **Tier 1 & Tier 2 Sandboxed Learning Suite** — browser-only pinned Pyodide WASM Python sandbox (zero host execution access), Excalidraw whiteboard, Kiwix offline reference library, Speaches local voice (STT/TTS), allowlisted SearXNG search, Caddy automatic HTTPS, and Uptime Kuma monitoring.
- **Built-In Dependency & Release Updater** — CLI (`core/updater.py`), Admin UI Updates tab, Dependabot configuration, and weekly dependency-updater workflow.
- **Real-Server Playwright E2E, PostgreSQL + Redis CI, and Staging Verifier** — added `scripts/staging_verify.py`, real-server Playwright dashboard E2E tests, and PostgreSQL 17 + Redis full-stack integration jobs.
- **Refreshed Website & AI-Readable Discovery Pages** — rebuilt `website/` with fixed vector OG preview card, dedicated `#safety` section, instant SSR first paint, `/sitemap.xml`, semantic HTML `/ai-summary/` (`FAQPage` + `TechArticle` JSON-LD), `/llms.txt`, `/llms-full.txt`, and AI crawler directives in `robots.txt`.

### Fixed
- **6-Slice Vertical Production & Security Audit** — resolved 16 production, security, COPPA, SQLCipher, and dashboard bugs across auth password-reset/email verification, cascading COPPA Study Vault & Open WebUI account hard-delete, encrypted session transcript decryption, active daily time limit enforcement, WebSocket `subscribe_profile` IDOR, Bearer-authenticated Anki blob downloads, Caddy `/health/*` routing, wrong-key SQLCipher handling, alert/incident acknowledgment sync, and `naked-eye` safety false positives.
- **CI/CD & Security Scanning 100% Green** — resolved PostgreSQL `LIKE` `%` parameter escaping in `safety/safety_monitor.py`, aligned CI matrix to Python 3.11/3.12 and Postgres 17, fixed CodeQL (`py/log-injection`, `py/incomplete-url-substring-sanitization`), Bandit (`B324`/`B608`), and `pip-audit` dependency CVEs.

### Changed
- **Parent & Admin Dashboard Ergonomics** — polished contrast, modal dialogs, alert deduplication, human-readable incident type labels, stat-grid layout, and mobile responsiveness.

## [Unreleased] - 2026-07-07

### Added
- **Pedagogy guidance-enforcer (homework integrity)** (#207, #208, #209) — a
  fail-open output post-processor for the one tutoring residual (the tutor
  occasionally hands over the final answer under a "just give me it" push). When
  it detects a revealed answer on a homework turn, it regenerates ONCE to withhold
  it and guide instead. An LLM "did this reveal the answer?" confirm runs on every
  homework turn (a minority of turns; it catches word-form reveals like "equals
  four" that a regex cannot); the rewrite is re-vetted through the safety
  `check_output` before it reaches the child, and any confirm/re-prompt error or
  timeout serves the original — it never blocks a turn. OFF by default
  (`GUIDANCE_ENFORCEMENT_ENABLED`); a blind-judged canary measured homework
  reveals converting pedagogy 0→2 with no correctness/tone regression.
- **Child-safety disclosure banner in the chat UI** — `scripts/owui_connect.py`
  now seeds a persistent, non-dismissible Open WebUI banner combining the
  AI-generated-content notice + the crisis/988 notice (vetted dashboard wording)
  into OWUI's `ui.banners` config, idempotently, for both the sqlite (home) and
  Postgres (k8s) paths. Runs as part of the existing deploy/seed step; closes the
  last chat-UI disclosure gap in `docs/compliance/REQUIRED_DISCLOSURES.md`.
- **Parent onboarding & child identity linking** (#194) — separates the three
  identities the schema was built for: a parent (dashboard account, no chat
  login), a child chat login (Open WebUI user id, stored on
  `child_profiles.owui_user_id`), and a child profile. The safety proxy now
  resolves each child by their own `owui_user_id`; an admin-gated
  `POST /api/admin/families` provisions a parent + per-child OWUI logins +
  linked profiles atomically, with compensating rollback.
- **Open WebUI as a first-class enterprise k8s workload** (#196) — Deployment +
  Service + PVC, its `openwebui` Postgres role/DB provisioned declaratively via
  CNPG `managed.roles` + a `Database` CRD (non-superuser, isolated from
  `snflwr_db`), NetworkPolicies that let OWUI reach only the safety proxy + its
  Postgres (never Ollama directly — enforced at L3/L4), a config-seed Job that
  wires the proxy bearer into OWUI's Postgres config, and a TLS ingress. The
  k8s enterprise stack is no longer API-only.

### Fixed
- **`OPEN_WEBUI_URL` server-to-server gap** (#195) — the `snflwr-api` container
  defaulted to an unreachable `localhost:3000`, breaking the admin OWUI-SSO
  bridge, profile sync, and the new families endpoint. Split into
  `OPEN_WEBUI_INTERNAL_URL` (server→OWUI, defaults to `OPEN_WEBUI_URL`) so the
  browser-facing value stays separate; wired into the compose files.
- **Open WebUI k8s pod would not start** (#197) — the upstream OWUI v0.9.6 image
  runs as root, so `runAsNonRoot: true` made the kubelet refuse the pod
  (`CreateContainerConfigError`). Caught on a live kind+Calico validation
  cluster. Set `runAsNonRoot: false` (capabilities still fully dropped +
  privilege escalation disabled + network-isolated).
- **Open WebUI could not cold-start under its own egress NetworkPolicy** (#198) —
  OWUI fetches its embedding model from HuggingFace at startup, which the egress
  policy blocks. Set `HF_HUB_OFFLINE=1` / `TRANSFORMERS_OFFLINE=1` so it loads
  the model from the PVC cache; documented the rollout order (first boot caches
  the model before the netpol is applied).

### Changed
- **CNPG off-cluster PITR is now opt-in** (#206) — the CloudNativePG cluster
  shipped an *active* `backup:` block with placeholder `s3://CHANGE-ME-bucket`
  values, so applying it would make CNPG silently fail WAL archiving (reads as
  "PITR is on"). The `backup:` block and `ScheduledBackup` are now commented out
  with step-by-step enablement docs; the default cluster stays 3-node HA with
  local WAL, and off-cluster archiving requires an operator to add real S3 creds.
- **Tutoring-eval scorer calibration** (#203, #204, #205) — fixed a family of
  deterministic-scorer bugs in `evals/tutoring/` (a fraction/word-form
  false-positive in reveal detection; homework refusals docked against a
  full-answer word floor; readability decaying on band width instead of absolute
  grades). Makes the eval's measurement trustworthy; no app/runtime change.

### Security
- **Open WebUI k8s hardening** (#198) — `seccompProfile: RuntimeDefault` on the
  OWUI Deployment + config-seed Job.
- **Version-update nag removed** (#193) — pinned OWUI is a deliberate choice;
  disabled the "new version available" banner.

## [Prior Unreleased] - 2026-06-27

### Changed
- **CI quality gates hardened** — pylint floor raised `5.0 → 8.0` (code sits at
  8.30); Bandit now *blocks* on medium-severity/medium-confidence findings (was
  high/high in `ci.yml`, advisory `|| true` in `security-scan.yml`); the JSON
  report generation stays non-blocking for artifact upload.
- **mypy now checks untyped function bodies** across `api/core/safety/storage/
  utils` (`check_untyped_defs = True`, removing the per-module opt-outs). Closed
  the resulting ~56 findings with real type annotations — including a latent
  `AttributeError` in `SessionCacheMixin` when Redis init takes the fallback
  path (`_redis` is now a class-level annotated default).

### Added
- **Scheduled DR drill** (`.github/workflows/dr-drill.yml`) — re-runs the
  Postgres backup/restore suite weekly (and on demand) so the restore guarantee
  stays honest between commits, independent of push-triggered CI.

- **Opt-in `gemma4:31b` high-end tutor tier** (`SNFLWR_ENABLE_GEMMA_31B`, GPU
  ≥26GB so it co-resides with the 8B safety classifier). A stronger-judge bake-off
  found it ~tied with `gemma4:e4b` on tutoring quality, so it's for big-GPU
  headroom, not better quality.
- **Hold-back streaming** (`CHAT_STREAMING_ENABLED`) — streams the tutor reply
  once the safety pipeline has vetted it (~1–2s first token vs buffered), without
  weakening output checking.
- **Self-healing GPU watchdog** (`scripts/gpu_watchdog.sh`) — auto-recovers the
  silent GPU→CPU fallback that made the tutor run ~20× slower undetected.
- **Scheduled, verified, alerting backups** — a daily compose `backup-cron`
  sidecar (home) and a k8s `backup-cronjob.yaml` (enterprise); a `verify`
  integrity action and operator-alert-on-failure; opt-in fail-closed off-host
  (rclone) copy.
- **Required disclosures surfaced in the dashboard** (AI-content + crisis/988
  footer; Settings "Safety & Disclosures") — `components/disclosures.js`.
- **Enterprise k8s hardening** — Ollama model `PersistentVolumeClaim` (no
  ~10–20GB re-pull on restart), daily backup CronJob, and load-balancer failover.
- **Tutor backbone switched to `gemma4:e4b`** (won the June 2026 tutoring
  bake-off); low-RAM fallback tiers were later removed (2026-09-10).
- **Guarded upgrade framework** — `./deploy.sh --upgrade <owui|ollama|model>`
  pulls, snapshots, smoke-tests, and auto-rolls-back per component. New scripts:
  `guarded_upgrade.sh`, `gh_latest_release.py`, `model_canary.py`,
  `owui_connect.py`. See `docs/guides/UPGRADE_FRAMEWORK.md`.
- **Semantic safety classifier enabled** — `deploy.sh` now pulls `SAFETY_MODEL`
  (default `llama-guard3:8b`) so the ML safety layer is on by default; an
  operator alert fires if it is disabled at startup.
- **Crisis escalation wired into the proxy path** students use — self-harm/major
  blocks now record a DB incident + parent alert (previously only on the
  unused `chat.py` route). Fail-safe.
- Open WebUI pinned via `OWU_IMAGE_TAG` (v0.9.6), Ollama via `OLLAMA_IMAGE_TAG`
  (0.30.10); `ENABLE_INITIAL_ADMIN_SIGNUP` for first-admin creation.
- **Open WebUI 0.10.x new-surface lockdown** — 0.10 introduced team
  folder-sharing, per-user webhooks, automations, a calendar, and a web/URL
  upload path. The compose env now explicitly denies every new student-reachable
  surface (`USER_PERMISSIONS_CHAT_WEB_UPLOAD/IMPORT`,
  `FEATURES_DIRECT_TOOL_SERVERS/AUTOMATIONS/USER_WEBHOOKS/CALENDAR`,
  `FOLDERS_ALLOW_SHARING`, public-sharing perms) plus global kill-switches
  (`ENABLE_USER_WEBHOOKS/AUTOMATIONS/CALENDAR/NOTES/CHANNELS`) — set even where
  the 0.10 default is already off, so an upstream flip can't reopen them. Kept
  for when 0.10 is adopted (see the revert note below).
- **Reverted the OWUI pin 0.10.2 → 0.9.6.** The 0.10.2 upgrade was attempted and
  fully wired (guarded upgrader, DB migrations, all fixes below), but OWUI 0.10's
  UI **cannot live-render our tutor's streamed answer**: gemma4:e4b emits a
  native `thinking` (reasoning) field, and 0.10's reasoning display leaves the
  answer blank until a page reload (the reply is generated and saved correctly).
  Proven not to be the proxy (direct-to-Ollama fails identically) and not
  OWUI-universal (a plain non-reasoning model renders live on 0.10). 0.9.6
  renders the reasoning stream fine. Re-adopt 0.10 once OWUI fixes its reasoning
  renderer or the tutor moves to a non-reasoning backbone. All proxy fixes and
  the lockdown are version-independent and stay.
- `docs/architecture/REQUEST_FLOW_AND_SAFETY.md`, `docs/compliance/REQUIRED_DISCLOSURES.md`.

### Changed
- **Versioned database migrations** — replaced the ad-hoc schema mechanisms
  (inline CREATE+ALTER on startup, the `schema.sql` differ, and loose `*.sql`
  files) with a single lightweight runner (`database/migrations/`). Migrations
  are ordered, dialect-aware (SQLite + Postgres), reversible to an explicit
  target, and tracked in a `schema_migrations` table. Existing databases are
  auto-detected and stamped at the baseline on first run; fresh installs run
  `0001 → head`. Startup, `database/init_db.py`, and `python -m database.migrate`
  all apply migrations through the runner; `storage/schema.py` is the single
  source of schema truth.

### Fixed
- **Tutor model is pinned server-side for students** (hardening, #190) — the
  Ollama proxy trusted the client-supplied `model` on `/api/chat`, so a crafted
  student request naming the raw backbone could run it unpinned (losing the
  tutor Modelfile's system/safety prompt). Student turns now coerce any model
  outside `_student_visible_models()` to the tutor before forwarding. The safety
  pipeline already ran regardless, so this closes a defense-in-depth gap.
- **Students can see the tutor model on Open WebUI ≥0.10** — 0.10 applies model
  access-control to base Ollama models, so a non-admin student's model dropdown
  came up **empty** and they couldn't start a chat at all. Set
  `BYPASS_MODEL_ACCESS_CONTROL=true` across the compose files: the `snflwr-api`
  proxy is the real enforcement point (it filters `/api/tags` per-student to
  only `snflwr.ai` and runs the full safety pipeline), so OWUI's gate is
  redundant here and only broke student access. Verified end-to-end: a
  provisioned student now selects the tutor, gets a rendered answer, and a
  blocked prompt shows the safe-redirect message.
- **Block / safe-redirect messages render on Open WebUI ≥0.10** — early gate
  responses (rate-limit, circuit, license, no-profile, COPPA, input-safety) were
  returned as a non-streaming `JSONResponse`, which OWUI 0.10 won't render when a
  stream was requested — a blocked child saw a blank bubble instead of the
  988/safe-redirect text. Blocks now honour the requested format: a single NDJSON
  chunk when `stream=True`, JSON otherwise.
- **Tutor answers render on Open WebUI ≥0.10** — the tutor is a reasoning model
  and emits a `message.thinking` field; OWUI 0.10's new reasoning display
  mishandled it on the proxied stream and rendered a blank answer. The proxy now
  strips `thinking` from every response path (streaming + non-streaming), keeping
  the model's reasoning server-side. `content` — the only field output-safety
  vets — is untouched, and the raw chain-of-thought never reaches a child.
- **API image now includes `database/`** — the Dockerfile never copied the
  `database/` package, so an image built from current `main` failed to boot
  (`No module named 'database'` once the migration runner loads at startup).
- **Database now actually encrypted at rest** — the image lacked a SQLCipher
  driver, so encryption silently fell back to plaintext. Ship `sqlcipher3-binary`;
  fix the schema-init and VACUUM paths that bypassed the encrypted adapter;
  persist `DB_ENCRYPTION_KEY` in `.env.home`.
- Open WebUI ↔ proxy authentication (model list was empty); student model
  visibility (students no longer see backbone/backup model variants);
  `deploy.sh` API wait-loop abort; safety-incident log file permissions.
- **Per-child COPPA consent gate now enforced on the native chat route too** —
  it previously lived only in the Ollama proxy, so an under-13 profile without
  verified consent could reach the tutor via `/api/chat/send`. Shared, fail-closed
  logic in `core/coppa_gate.py`; both paths use it.

### Security
- **Production security gate no longer skippable via env-var inconsistency** —
  `is_production()` (which drives the prod hardening checks) now honors both
  `ENVIRONMENT` and `SNFLWR_ENV`; setting only `SNFLWR_ENV=production` previously
  bypassed the entire gate.
- **Raw Ollama endpoints locked down** — `/api/generate`, `/api/embed*` (raw,
  unfiltered completion) and `/api/pull|delete|copy` (model management) are now
  genuine-admin-only; students can only reach the safety-gated `/api/chat`.
- **Safety classifier fails closed** when unavailable (`SAFETY_CLASSIFIER_REQUIRED`
  defaults true; under-13 always blocked).
- **SMTP/`ADMIN_EMAIL` hard-required in production** — a blank destination/
  credentials now fails startup instead of silently dropping child-safety and
  operator alerts.
- Note: the `[1.0.0]` "AES-256 encryption for data at rest" entry was
  aspirational — at-rest encryption is actually enforced as of this release.

## [1.0.0] - 2026-01-09

### Added
- **Core Platform**
  - K-12 safe AI learning platform with privacy-first design
  - Offline operation support via USB deployment
  - Multi-child profile management with age-appropriate content filtering

- **Security & Encryption**
  - AES-256 encryption for data at rest
  - Argon2id password hashing with PBKDF2 fallback
  - CSRF protection with double-submit cookie pattern
  - Rate limiting with Redis (in-memory fallback)
  - HSTS header enforcement
  - Generic exception handler to prevent stack trace leakage

- **Safety Features**
  - Multi-layer content filtering for child safety
  - Real-time safety monitoring
  - Incident logging and parent alerts
  - Age-adaptive response validation

- **Authentication & Authorization**
  - JWT-based authentication
  - Parent/child account hierarchy
  - Session management with secure token handling

- **API**
  - 43 REST endpoints
  - WebSocket support for real-time chat
  - Comprehensive input validation via Pydantic

- **Database**
  - SQLite for development/small deployments
  - PostgreSQL support for enterprise scale
  - Optional SQLCipher encryption for SQLite

- **Compliance**
  - COPPA compliance for children under 13
  - FERPA compliance for educational records
  - Parental consent verification
  - Audit logging for all sensitive operations

- **CI/CD**
  - GitHub Actions with 9 CI jobs
  - Security scanning (CodeQL, Trivy, Bandit, Gitleaks)
  - Multi-Python version testing (3.10, 3.11, 3.12)
  - 70% code coverage requirement

- **Documentation**
  - 69 markdown documentation files
  - API reference and examples
  - Deployment guides (Docker, Kubernetes, USB)
  - Compliance documentation

### Security
- All security headers implemented (CSP, X-Frame-Options, X-Content-Type-Options, HSTS)
- No hardcoded secrets
- PII-safe logging
