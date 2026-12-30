# Demo script

About five minutes. It shows a successful investigation, an approval by a second person, a prevented duplicate and an outage. No AI model is needed.

All steps were tried in a browser on 2026-12-30, on a new copy of the application.

## Prepare

Use a separate copy, so that your own data stays as it is. From the main folder:

```bash
export WEB_PORT=3100 API_PORT=8100
docker compose -p resolveops-demo up --build --wait
```

Open <http://localhost:3100> in a **private window**. Otherwise the sign-in also replaces the one of an application at port 3000. Keep this terminal open for step 4.

## 1. Investigate (about 90 seconds)

| Do | Say |
|---|---|
| Sign in as **Avery Lin**. Open the case of order **NS-1001**. | "A customer asks where the order is. Normally I would open three systems and look for a policy." |
| Select **Run investigation**. | "The application reads the order, payment and delivery records from a separate service, through MCP." |
| Point at **Ticket permitted** and the four conditions. | "Fixed rules decide this. No AI model is involved." |
| Select the link **POL-DELAY@3#3**, then go back. | "Every finding has its source. This is the exact policy version that was used." |

The number of business days is large, because the sample order is from March 2026.

## 2. Approve (about 60 seconds)

| Do | Say |
|---|---|
| Select **Propose ticket**, then **Open proposal**. | "I can propose, but I cannot approve. The page tells me that this is my own proposal." |
| Sign out. Sign in as **Rowan Hale** and open **Approvals**, then **NS-1001**. | "A different person, with the Reviewer role, sees the exact ticket and its evidence." |
| Select **Approve and create ticket**. | "Now the system reads everything again. If a fact had changed, there would be no ticket." |

A ticket number that begins with `tkt_` appears.

## 3. Prevent a duplicate (about 60 seconds)

| Do | Say |
|---|---|
| Sign in as **Avery Lin**. Create a **New case** for order `NS-1001` with any question. | "The customer writes again, and a second case is opened." |
| Select **Run investigation**. | "All conditions are still met." |
| Point at **No ticket permitted** and "A ticket of this type is already open for this order." | "But a ticket is already open, so there is no button to propose another. The database has the same rule, for two people who click at the same time." |

## 4. Show an outage (about 90 seconds)

| Do | Say |
|---|---|
| Create a **New case** for order `NS-1003`. | "This order has conflicting records." |
| In the terminal: `docker compose -p resolveops-demo stop commerce` | "The system with the records is now down." |
| Select **Run investigation**. Point at **Cannot be decided**. | "It says that the systems could not be read, and that this does not mean 'no record'. No ticket is possible. It does not guess." |
| In the terminal: `docker compose -p resolveops-demo up --no-build --wait commerce` | "The service is back." |
| Select **Investigate again**. | "Now it finds the real problem: the parcel was marked as delivered and then scanned at a hub. The policy permits a different type of ticket for this." |

## Optional: the audit trail (30 seconds)

Sign in as **Morgan Reyes** and open **Audit trail**. Each step has a person, a time and a request ID. The same ID is in the logs of both services.

## If someone asks about AI

> "The application works without a language model. Policy search uses a small local embedding model. I also built the interface and the checks for generated explanations, and tested a local model. It made serious mistakes, and my second evaluation is incomplete. So it is not connected."

The [evaluation summary](evaluation-summary.md) has the details.

## Clean up

This deletes only the demo copy and its data:

```bash
docker compose -p resolveops-demo down --volumes
unset WEB_PORT API_PORT
```
