# Phone calls for testing (Twilio + LiveKit SIP)

Lets testers reach the voice agent by phone: they call a Twilio number, or the agent calls them.
The call reaches the same LiveKit worker and speech pipeline as the browser page. This is for
testing only: one US number, a fixed list of tester numbers, and no consent, DND, or
calling-hours checks (those are in [conversation-policy.md](specs/conversation-policy.md) and
are not built yet).

Status: the code and its tests exist. A real call through Twilio has **not** been placed yet.

## How a call flows

```text
Incoming:  tester's phone → Twilio number → Elastic SIP trunk (origination) → LiveKit SIP
           → inbound trunk (allowed callers only) → dispatch rule → room "inbound-…"
           → worker claims the one session from the API → opening line

Outgoing:  python -m voice_plane.phone dial +91… → API (loopback only, allowed numbers only)
           → room "phone-<session>" + worker dispatch → LiveKit dials through the outbound
           trunk → Twilio termination → tester's phone rings → worker opens once answered
```

Phone and browser calls share one session slot: while a phone call is active, the page shows
"busy", and the other way round. Hanging up ends the session at once; when the agent finishes
the script, the API deletes the room, which hangs up the phone.

## 1. Twilio console

1. **Upgrade the account** if it is still a trial. A trial account plays a notice at the
   start of every call and can only call verified numbers.
2. **Buy a US local number** with Voice capability (Phone Numbers → Buy a number).
3. **Create an Elastic SIP trunk** (Elastic SIP Trunking → Trunks → Create new SIP Trunk).
4. **Origination** (incoming): add an Origination URI
   `sip:<your LiveKit SIP URI>;transport=tcp`. The SIP URI is in LiveKit Cloud under Settings →
   Project, for example `sip:abc123xyz.sip.livekit.cloud`. Twilio needs `;transport=tcp`.
5. **Termination** (outgoing, optional): choose a Termination SIP URI such as
   `voice-prototypr-test.pstn.twilio.com`. Under Authentication → Credential Lists, create a
   list with a username and password and select it.
6. **Numbers**: add the number from step 2 to the trunk.
7. **Calling India** (outgoing): under Voice → Settings → Geo permissions, allow India.
   Without it, Twilio refuses calls to +91 numbers.

## 2. Settings

In `.env` (see `.env.example`):

| Variable | Value |
|---|---|
| `PHONE_NUMBER` | The Twilio number, E.164, e.g. `+14155550100` |
| `PHONE_ALLOWED_NUMBERS` | Comma-separated tester numbers, E.164, e.g. `+919876543210,+919812345678`. Only these may call in or be dialled |
| `PHONE_INBOUND_CALL` | Optional call type for incoming calls (an id from `tenant.yaml`); empty uses the default |
| `TWILIO_TERMINATION_URI` | Optional, for outgoing calls: the URI from step 5 |
| `TWILIO_SIP_USERNAME`, `TWILIO_SIP_PASSWORD` | The credential list entry from step 5 |

The LiveKit settings are the ones live mode already uses.

## 3. LiveKit trunks and dispatch rule

```bash
.venv/bin/python -m voice_plane.phone setup
```

This creates, in the LiveKit project:

- an inbound trunk for `PHONE_NUMBER` that LiveKit answers only for `PHONE_ALLOWED_NUMBERS`;
- a dispatch rule that puts each incoming call in its own `inbound-…` room and dispatches the
  `voice-plane` worker;
- an outbound trunk through Twilio's termination URI, when `TWILIO_TERMINATION_URI` is set.

It replaces the trunks and rule it created before (matched by name), so run it again after
changing the numbers. To see what LiveKit has:

```bash
.venv/bin/python -m voice_plane.phone status
```

## 4. Test calls

Start every service in live mode as in the README (`scripts/voice up`), then:

- **Incoming**: call the Twilio number from an allowed phone. The agent speaks the opening.
- **Outgoing**: from the machine running the API:

```bash
.venv/bin/python -m voice_plane.phone dial +919876543210 --call follow-up
```

The dial request goes to the API's `/internal/phone/dial`, which is served only on loopback
and needs `INTERNAL_SECRET`; the public page cannot place calls. With `CALL_RECORDS_DIR` set,
each call's record notes its `channel` (`browser`, `inbound`, or `outbound`).

## What to check on the first calls

- **Recognition on phone audio.** Phone audio is 8 kHz, narrower than the browser's; the
  worker resamples it to 16 kHz, but Gemma's accuracy on Hinglish phone audio is unmeasured.
  Compare transcripts in the call records with what was said.
- **Turn timing.** Phone networks add delay and jitter; the `VAD_*` values were tuned on
  browser calls.
- **Outgoing caller ID.** Indian carriers may label or block calls from a +1 number.

## Limits and next steps

- US number only. Indian (+91) numbers need an Indian provider with media kept in India
  (Plivo or Exotel, with the LiveKit project pinned to India), and business KYC.
- No transfer to a human, no answering-machine detection, no DTMF.
- A busy or refused incoming call is hung up without a message.
