---
---

# A Rented Graphics Card for a School's Own Server

> **Not ready for students.** The rented card runs the tutor with vLLM, and the tutor has to be certified
> for it first. Until then snflwr.ai keeps tutoring switched off there. What follows is for trying it out
> with test students and made-up messages.

The school's own server runs snflwr.ai, its database and the web pages. A rented computer in the school's
own Microsoft Azure account has the graphics card, runs the models and nothing else. The school pays
Microsoft directly. snflwr.ai is not part of that contract and has no access to either computer.

If your server has a graphics card of its own, you don't need any of this, and nothing changes for you.

- [What leaves the building](#what-leaves-the-building)
- [What it costs](#what-it-costs)
- [When the card is off, slow or gone](#when-the-card-is-off-slow-or-gone)
- [Set it up](#set-it-up)
- [What switches the card off](#what-switches-the-card-off)
- [Change something later](#change-something-later)
- [Stop renting](#stop-renting)
- [When something is wrong](#when-something-is-wrong)

---

## What Leaves the Building

What a student writes, the tutor's replies and the questions of the safety checks go to the rented
computer. So a company outside the school handles students' messages. Before the first real student uses
it, ask the person who is responsible for student data at your school or district whether your agreement
with Microsoft covers this.

- **Only the messages go there,** with pictures if a student adds one. Who writes them stays on the school's
  server: name, email address and login. A student who writes their own name in a message sends it along.
- **The line is encrypted** (TLS 1.3), and both sides show a certificate that was made for this pair. The
  rented computer answers only to your server's key, and your server sends nothing to a computer with
  another key. Azure's firewall also lets in only your school's address.
- **Nothing is kept there.** The programs that read messages have no disk to write to, no way to the
  internet and no log of what is written.
- **The database stays at the school,** with accounts, chats and alerts.

---

## What It Costs

Prices of December 30, 2026, in dollars, for the RTX PRO 6000 with 96 GB
(`Standard_NC144lds_xl_RTXPRO6000BSE_v6`). Azure shows today's price before you rent anything.

| On school days | Spare capacity (the default) | If Azure never has any to spare | Only the usual price (`--full-price`) |
|---|---|---|---|
| 8:00 to 11:00 | **$115 a month** | $430 | $409 |
| 8:00 to 16:00 | **$225 a month** | $1,026 | $1,005 |

This is for a month without days off, with 15 minutes to warm up each morning, in Azure's regions Iowa,
Virginia and Arizona. In its Texas region the card costs a fifth more. The first start downloads about
50 GB and costs about $10 more, once.

- **Spare capacity ("Spot")** is what Azure has left over, for about a fifth of the usual price. Azure can
  take it back at any moment, with 30 seconds' notice or none. Then the second computer, at the usual
  price, starts by itself, and the tutor pauses for about 15 minutes. Nobody can say beforehand how often
  that happens.
- **Both computers cost about $22 a month each while they are off,** for the disk and the address.
- **The card needs nothing for each student.** Fewer hours are what saves money, so give the script only the
  hours in which students use the tutor.

---

## When the Card Is Off, Slow or Gone

The safety checks go on at the school. Its server has both safety models loaded and does a check itself
when the card takes longer than 20 seconds, fails or is off.

- **The tutor is away.** Students read that it will be back for the next lessons, or that they should try
  again. What they write is still checked, they still get help lines, and adults are still told.
- **Checks take longer,** because the server's processor does one after the other. Messages in which a
  student may be writing about themselves are checked before schoolwork. A message that could not be
  checked in time is checked again, so when a whole class writes at once, some alerts come later.
- **With neither the card nor the server's own models,** messages that only a model could clear are
  refused, and the server goes on trying to check them.
- `ADMIN_EMAIL` **gets an email** when the card has been away for 20 minutes during lessons, when the
  server's own safety models don't answer, when the card is still on two hours after the last lesson, and
  30 days before the keys end.

---

## Set It Up

You need:

- A server at the school with at least 24 GB of memory. The two safety models take about 15 GB of it. The
  faster its processor, the quicker the checks while the card is off.
- One fixed internet address for that server. Your network administrator knows it.
- An Azure subscription of the school or district, and somebody who is its **Owner**. The setup gives the
  timetable permission to start and release the two computers, which only an owner can do. Pay-as-you-go
  and Enterprise Agreement subscriptions can rent spare capacity.

### 1. Ask Azure for the card

New subscriptions may not rent large graphics cards. In the [Azure portal](https://portal.azure.com),
search for **Quotas**, choose **Compute**, and pick the region (Central US, unless you choose another
below). Select each of these rows, choose **New Quota Request** and enter 144:

- the family of the **NCv6 RTX PRO 6000** sizes, for the usual price
- **Total Regional Spot vCPUs**, for spare capacity

Azure's guides are [here for a family](https://learn.microsoft.com/en-us/azure/quotas/per-vm-quota-requests)
and [here for Spot](https://learn.microsoft.com/en-us/azure/quotas/spot-quota). An answer can take some
days. This costs nothing.

### 2. Prepare the school's server

Follow [enterprise/README.md](../../enterprise/README.md) up to its build step, and build without the tutor:

```bash
enterprise/build.sh --rented-card
```

Check that `SNFLWR_TIMEZONE` in `.env.production` is the school's, such as `America/Chicago`. The timetable
goes by it.

### 3. Write the files

```bash
python3 scripts/rented_card_azure.py \
  --school-address 198.51.100.7 \
  --hours "mon-fri 08:00-11:00" \
  --days-off "2027-03-15/2027-03-19, 2027-05-31" \
  --email it@school.example
```

Put in your server's internet address, your lesson hours, your days off, and who hears about the cost. The
script prints what a month costs. It rents nothing. `--help` lists the rest, such as another region.

It writes to `docker/compose/rented-card/`. **`azure/parameters.json` and both `keys` folders hold
secrets.** Whoever has them can use your card. Don't send them by email, and delete copies you made.

### 4. Rent it

Do this on the morning of a school day. The first start takes up to 90 minutes, and the daily switch-off
after the last lesson would cut it short.

1. In the Azure portal, search for **Deploy a custom template**, and choose **Build your own template in the
   editor**.
2. **Load file** `azure/template.json`, then **Save**.
3. **Edit parameters**, load `azure/parameters.json`, then **Save**.
4. Under **Resource group**, choose **Create new** and name it `snflwr-card`. Put nothing else into it.
5. **Review + create**, look at the price, then **Create**. From here on it costs money.

Or on the command line:

```bash
az group create --name snflwr-card --location centralus
az deployment group create --resource-group snflwr-card \
  --template-file docker/compose/rented-card/azure/template.json \
  --parameters @docker/compose/rented-card/azure/parameters.json
```

### 5. Check the budget email

Azure has [no spending limit](https://learn.microsoft.com/en-us/azure/cost-management-billing/manage/spending-limit)
for these subscriptions. The template makes a budget instead: an email comes at 80% of it, when it is
reached, and as soon as Azure expects the month to go over it. Nothing is switched off by it.

Search for **Budgets** in the portal, choose the resource group `snflwr-card` as the scope, and see that
the budget is there with the right address. If it is missing, or somebody else should be told too, choose
**Add**: monthly, one and a half times what the script says a month costs, with emails at 80% and 100% of
the actual cost and at 100% of the forecast.

Azure counts costs some hours late, so the email isn't the first line of defense. The timetable is.

### 6. Start the school's server

```bash
docker compose --env-file .env.production \
  -f docker/compose/docker-compose.yml \
  -f docker/compose/rented-card/docker-compose.rented-card.yml up -d
```

Use both files in every later command, and leave out `docker-compose.gpu.yml`.

### 7. See it go off

On the first day, look at both computers in the portal about 15 minutes after the last lesson. They have to
say **Stopped (deallocated)**. "Stopped" alone still costs money.

---

## What Switches the Card Off

Three things, and none of them needs the school's server:

1. **A timetable in Azure** (the Logic App `snflwr-card-timetable`) looks every five minutes. It starts one
   computer 15 minutes before a lesson, and releases whatever is on outside of the lessons.
2. **Azure's daily shutdown** releases both computers after the last lesson of the day, even if the
   timetable fails.
3. **The school's server** can't switch it off, but it notices: `ADMIN_EMAIL` gets an email when the card
   is still on two hours after the last lesson.

The server at the school does the safety checks when the card goes, so switching it off never cuts one
off for good.

To switch it off **right now**, open the Logic App in the portal and choose **Disable**, then open each
computer and choose **Stop**. With only the second step, the timetable would start it again. To go back,
choose **Enable**.

---

## Change Something Later

| What | How |
|---|---|
| Hours, days off, email, budget | Run the script again with all options. Delete the budget `snflwr-card` in the portal, because Azure can't change the month in which one began. Repeat [step 4](#4-rent-it) with the same resource group, then [step 6](#6-start-the-schools-server) |
| New keys, before they end or because somebody else saw them | Add `--new-keys`, [stop renting](#stop-renting), then steps 4 to 6 |
| A new version of snflwr.ai | Update the school's server, run the script again, [stop renting](#stop-renting), then steps 4 to 6 |

Azure hands a computer its files only when it is made. That is why new keys and new versions need new
computers. Nothing is lost, because nothing is kept there.

---

## Stop Renting

In the portal, open the resource group `snflwr-card` and choose **Delete resource group**, or:

```bash
az group delete --name snflwr-card
```

This ends every cost, including the one for the disks and addresses. Until there is another card, the
tutor is away, and the server at the school goes on checking messages.

---

## When Something Is Wrong

| What you see | What to look at |
|---|---|
| The deployment says that a quota is exceeded | [Step 1](#1-ask-azure-for-the-card). Both quotas are needed, in the region that the script used |
| Only the budget can't be made | A subscription has to be up to two days old for that, says [Azure](https://learn.microsoft.com/en-us/azure/cost-management-billing/costs/quick-create-budget-template). If there is an older budget named `snflwr-card`, delete it. Then deploy again, or [add one by hand](#5-check-the-budget-email) |
| The deployment isn't allowed to make a role assignment | Whoever deploys has to be an **Owner** of the subscription |
| The tutor stays away in the morning | The runs of the Logic App `snflwr-card-timetable`. When Azure has no computer at either price, it tries again every five minutes |
| A computer runs and the tutor doesn't answer | On the computer's page in the portal, **Run command** > **RunShellScript** with `cloud-init status --long; nvidia-smi; docker ps -a`. A new computer downloads for up to 90 minutes |
| It never answered | Your server's internet address may be another one than `--school-address`. `curl https://api.ipify.org` on the server shows it |
| "The rented graphics card is still on" | [Switch it off](#what-switches-the-card-off), then look at the runs of the Logic App |
| "The rented graphics card has other safety models" | For each model that the email names, run `docker exec snflwr-ollama ollama pull NAME` on the school's server, then `docker restart snflwr-ollama` after school. If the next email still names it, the card has the older one: [stop renting](#stop-renting), then steps 4 to 6 |
| "This server's own safety models don't answer" | `docker logs snflwr-ollama` on the school's server, and its free memory |

There is no way to sign in to the rented computer over the internet, on purpose.
