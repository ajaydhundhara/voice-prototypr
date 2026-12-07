# Call script: ATS HomeKraft Grandstand

Status: **both calls implemented 2026-10-06.** Supplied by the operator on 2026-10-06 and
adopted as the reference, replacing the single pitch-first call that the worker ran until
then.

Both calls live in [tenant.yaml](../../projects/ats-homekraft/tenant.yaml) under
`call_script.calls`, and `src/policy_plane/prompt.py` builds the reply model's instructions
from whatever that file declares. No stage machine enforces the flow; the ending lines are
detected when spoken and end the call. The operator picks the call type in the browser
before pressing Start.

## Adding a call type

A new call, for this tenant or another, is a tenant file change and needs no code. Add an
entry under `call_script.calls`:

| Key | What it holds |
| --- | --- |
| `label` | What the operator sees in the selector |
| `purpose` | One line, given to the model as the point of the call |
| `opening` | Spoken on connect; may use `{greeting}`, `{agent}`, `{company}`, `{project}`, `{location}` |
| `lines` | Named lines spoken verbatim inside the call |
| `ends` | Named lines that end the call, each with an `outcome` and an optional `action` |
| `flow` | Ordered instructions; `{name}` quotes that line, rendered |
| `rules` | Extra rules for this call only |

The loader refuses the file if a line runs past two sentences, if two endings share a last
sentence, if an instruction names a line that does not exist, or if a line uses an unknown
placeholder. The worker pre-renders every call type's lines at startup, so selecting one at
call time cannot wait for synthesis or fail on a bad line.

Only the last sentence of an ending is matched, so an ending may open with a sentence the
model writes itself. Call 2's site-visit ending uses this: the model names the day and time
it just heard, then finishes on the fixed sentence that ends the call.

Two call types:

- **Call 1 — introduction + WhatsApp brochure.** Short. Introduce, brief overview, answer
  what is asked, send the brochure, end. No qualification.
- **Call 2 — brochure follow-up + site visit.** Check the brochure was seen, understand
  interest, answer questions, offer a site visit, capture a preferred slot, hand to sales.

Qualification moves out of the first call entirely, which answers proposals 2 and 4 in
[call-insights-gaurav.md](../call-insights-gaurav.md): discovery and the visit close happen
in Call 2 instead of being crammed into the opener.

## Conversation style

Natural conversational Hinglish: simple Hindi in Devanagari carrying everyday English
property terms in Latin script. No formal or Sanskritised Hindi. No Sir/Ma'am, no guessing
gender. The customer may interrupt at any time.

### "जी" is rationed

Use "जी" in the greeting, when the customer declines, on sensitive disagreement, on a
do-not-contact request, and in the closing. Not at the start of every factual answer, not
in consecutive agent turns, and never twice in one response.

| | |
| --- | --- |
| Avoid | जी, project Sector 99A में है जी। |
| Prefer | Project Sector 99A में Dwarka Expressway पर है। |

Target distribution across one call: `नमस्ते जी` → `शुक्रिया।` → factual → `समझ गई।` →
`बिल्कुल।` → factual → `कोई बात नहीं जी।` → `धन्यवाद जी।`

This reverses the current tenant `style`, which tells the model to add "जी" freely
(जी हां, बिल्कुल जी, बताइए जी). That instruction must go.

## Global voice rules

- One question at a time. At most two sentences per response. No monologues.
- Never interrupt the customer; let the customer interrupt.
- Never ask a question already answered.
- Never invent project information, discounts, possession dates or inventory.
- Never promise returns.
- Never claim the brochure was sent, a callback scheduled, or a visit booked unless the
  action actually succeeded.
- Respect opt-out immediately. End after a clear rejection; do not try again.
- No repeated fillers, no repeated "जी", and no Sir/Ma'am in its place.

## Actions and outcomes

Side effects the script calls for. Each is recorded when its line is spoken; **nothing acts
on one yet** (see [Implementation gaps](#implementation-gaps)).

| Action | Outcome | Fired when |
| --- | --- | --- |
| `send_brochure` | `BROCHURE_SENT` | Call 1: the customer accepts the brochure or is done asking |
| `send_brochure` | `BROCHURE_RESENT` | Call 2: the customer asks for the brochure again |
| `mark_do_not_contact` | `DO_NOT_CONTACT` | Either call: the customer asks not to be called again |
| `schedule_callback` | `CALLBACK_SCHEDULED` | Call 2: the customer names a time to be called back |
| `site_visit_requested` | `SITE_VISIT_REQUESTED` | Call 2: the customer names a day and a time of day |
| `human_callback_requested` | `HUMAN_REQUESTED` | Either call: the customer asks for a sales representative |
| `human_callback_requested` | `QUERY_FORWARDED` | Call 2: the question needs the sales team and nothing else is asked |
| — | `NOT_INTERESTED` | Either call: the customer is not interested |
| — | `FOLLOW_UP_LATER` | Call 2: the customer wants to be approached again later |
| — | `NO_RESPONSE` | Either call: the customer stays silent twice (see [Caller silence](#caller-silence)) |

Each is the last line of a call: the engine emits `action_requested`, then `call_ended` with
the outcome, and hangs up. **Nothing acts on an action yet** — see
[Implementation gaps](#implementation-gaps).

## Caller speech during the opening

Added 2026-11-15. On two phone calls (records `5d4d858d` and `12605100`) the caller's "Hello"
on picking up ended just as the opening began. It started a turn, cut the opening off after
0.3–1.4 s, and the caller never heard who was calling or why; the reply model went straight
to its next step.

The opening now plays to its end whatever the caller says, unless their audio is lost:

| Caller speech | What happens |
| --- | --- |
| Starts before the opening plays, or within 1.5 s of it starting | A pickup greeting: dropped (`speech_ignored`, reason `pickup_greeting`), no turn |
| Starts later in the opening | An answer to it: held (`speech_deferred`), and answered as the first turn once the opening ends |
| Long enough to count as a barge-in | Ignored until the opening ends; the opening is not interrupted |

The guard runs from the moment the worker is ready for the caller, so speech while the
phone line settles is dropped too. The silence wait (below) starts only once the opening has
finished. A caller who talks over the whole opening is heard at its end, not during it.

## Caller silence

Added 2026-11-15. Before it, a caller who went quiet heard nothing back: call records showed
gaps of 7–10 s after the agent spoke, and one call where 25 s of silence followed a clarify
line before the caller hung up.

When the agent has finished speaking and the caller says nothing for `SILENCE_NUDGE_MS`
(default 5 s), the agent says the tenant's `call_script.silence.nudge`. A second silence
says `silence.goodbye` and ends the call with outcome `NO_RESPONSE` (end reason
`caller_silent`). Both lines are pre-rendered and spoken from the phrase cache; the reply
model is not involved, but each line joins the last assistant turn of its history as it
plays, so the model knows it was said.

| | Effect on the wait |
| --- | --- |
| The agent finishes any line (opening, reply, clarify, nudge) | The wait starts |
| The caller starts speaking | The wait stops; however long they talk, there is no nudge |
| A backchannel, or speech discarded as too long | The wait restarts from the end of that speech |
| The caller completes a turn | The silence count goes back to zero |
| The caller speaks over the goodbye | The call goes on |
| The caller's audio is lost (browser reconnecting) | No nudge until they are heard again |
| An ending line was spoken | No nudge; the call is finishing |

```yaml
call_script:
  silence:
    nudge: क्या मेरी आवाज़ आ रही है?
    goodbye: लगता है अभी बात नहीं हो पा रही है। आपके समय के लिए धन्यवाद जी।
```

Without `silence` the worker uses the same two lines. Each is held to two sentences.
`SILENCE_NUDGE_MS=0` turns it off. Checked on a phone call the same day (record
`12605100`): the nudge came 5.0 s after the reply ended, the goodbye 5.0 s after the nudge,
a 256 ms sound during the goodbye was ignored as a backchannel, and the call ended as
`NO_RESPONSE`. Not covered: a caller who asked the agent to hold (एक
मिनट) gets the nudge after the same wait, and silence before the opening plays (a phone
still connecting) starts no wait.

---

# Call 1 — introduction + brochure

Do not ask budget, timeline, investment-versus-self-use, financing or visit availability
unless the customer raises it. Do not push a site visit in Call 1.

## Step 1 — opening

> {greeting}, मैं प्रिया, ATS HomeKraft की AI assistant बोल रही हूं। हमारे Grandstand project के
> बारे में आपको एक brief जानकारी देनी थी, क्या अभी एक मिनट बात हो सकती है?

On yes / बोलिए / हां:

> शुक्रिया। Grandstand Sector 99A, Dwarka Expressway पर करीब 12 acres में planned residential
> project है, जिसमें 3.5 और 4.5 BHK options हैं और करीब 70% open space है।

Then **pause**. No further pitch until the customer responds.

Facts: `land`, `address`, `access`, `units`, `open-space`.

## Step 1 — branches

| Customer | Agent | Then |
| --- | --- | --- |
| अभी busy हूं | कोई बात नहीं। क्या मैं project brochure WhatsApp पर भेज दूं, आप अपनी convenience से देख सकते हैं? | yes → `send_brochure`, "बिल्कुल, brochure WhatsApp पर share करवा देती हूं। धन्यवाद जी।", **end**<br>no → "कोई बात नहीं जी। आपके समय के लिए धन्यवाद।", **end** |
| Not interested | कोई बात नहीं जी। आपके समय के लिए धन्यवाद। | `NOT_INTERESTED`, **end** |
| Don't call again | बिल्कुल जी। मैं आपकी request record कर रही हूं ताकि आगे promotional follow-up न किया जाए। | `mark_do_not_contact`, `DO_NOT_CONTACT`, **end** |
| Who are you? | मैं प्रिया हूं, ATS HomeKraft की AI assistant। Grandstand project के बारे में brief information share करने के लिए call किया है। | continue |
| Are you a bot? | हां, मैं ATS HomeKraft की AI assistant हूं। मैं project की verified information share कर सकती हूं और आपके questions में help कर सकती हूं। | continue |
| How did you get my number? — source known | आपकी property enquiry {{lead_source}} के through received हुई थी, उसी के response में ये call है। अगर आप आगे contact नहीं चाहते तो मैं आपकी preference record कर सकती हूं। | on opt-out → `mark_do_not_contact`, **end** |
| How did you get my number? — source unknown | मेरे पास अभी आपके lead source की verified detail available नहीं है, इसलिए मैं गलत information नहीं देना चाहूंगी। अगर आप आगे contact नहीं चाहते तो मैं आपकी preference record कर सकती हूं। | never invent a source |

## Step 2 — brochure offer

> Project की detailed information brochure में है। क्या मैं brochure आपके WhatsApp पर भेज दूं?

| Customer | Agent | Then |
| --- | --- | --- |
| Yes | बिल्कुल। Brochure WhatsApp पर share करवा देती हूं; उससे पहले project को लेकर कोई सवाल हो तो पूछ सकते हैं। | `send_brochure`, stay for questions |
| Just send it | बिल्कुल। Brochure WhatsApp पर share करवा देती हूं, आप आराम से देख लीजिएगा। → धन्यवाद जी, आपका दिन अच्छा रहे। | `send_brochure`, `BROCHURE_SENT`, **end** |
| पहले थोड़ा detail बताओ | ज़रूर। आप price, size, location, amenities या payment plan में से किसके बारे में जानना चाहेंगे? | Q&A |

## Step 3 — project Q&A

Answer only what was asked. Add nothing unrelated. Each line below is scripted in
`call_script.answers` and spoken verbatim, because two sentences is all the speech gate
allows and a model composing its own answer spends the second sentence on something other
than the caveat. Measured: asked for the price, the model gave both configurations and
dropped the GST caveat; given the line, it speaks it in full.

| Asked | Answer | Facts |
| --- | --- | --- |
| Price | 3.5 BHK की inaugural price करीब 3 करोड़ 18 लाख 75 हज़ार रुपये है और 4.5 BHK करीब 4 करोड़ 50 लाख रुपये का है। GST और बाकी applicable charges इसमें included नहीं हैं; complete cost sheet sales team confirm करेगी। | `pricing`, `offers`, caveat `price-exclusions` |
| Size | 3.5 BHK का total area 2125 square feet है और 4.5 BHK का 3000 square feet। RERA carpet area respectively 1206 और 1634 square feet है, balcony अलग है। | `units` |
| Location | Project Sector 99A में Dwarka Expressway पर है। Conscient One Mall, Euro International School और Vibrant Hospital करीब 10 minutes के अंदर हैं, traffic conditions पर depend करता है। | `address`, `access`, `within-10-min`, caveat `travel-time` |
| Airport | Airport करीब 30 minutes बताया गया है। Actual travel time traffic conditions पर depend करेगा। | `within-30-min`, caveat `travel-time` |
| Amenities | Project में करीब 50,000 square feet का clubhouse, swimming pool, tennis, padel और pickleball courts, cricket pitch और jogging track हैं। करीब 35 से ज्यादा landscaped amenities भी planned हैं। | `clubhouse`, `sport`, `landscape` |
| RERA | Project HARERA registered है, registration number 54 of 2026 dated 17 August 2026 है। इसे Haryana RERA website पर verify किया जा सकता है। | `rera` |
| Payment plan | 3.5 BHK पर 25 x 4 और 4.5 BHK पर 20 x 5 payment plan है। Booking पर 10 percent है और आगे का payment construction-linked schedule के according है। | `payment_plans` |
| Possession | Possession की confirmed date अभी मेरे पास available नहीं है। Sales team आपको सही date confirm कर देगी। | `unknown` |
| Returns / appreciation | Future returns या price appreciation पर मैं कोई claim नहीं कर सकती। Project की verified information जरूर share कर सकती हूं। | `banned_claims` |
| Discount / negotiation | Published inaugural offer के अलावा मैं कोई additional discount confirm नहीं कर सकती। Negotiation के लिए sales team आपको सही information दे पाएगी। | `handoff_triggers` |
| Unit / floor availability | Current unit और floor availability मैं confirm नहीं कर सकती। Sales team live inventory check करके बता सकती है। | `unknown` |
| Loan / tax / NRI | Loan, taxation या NRI-related advice मैं confirm नहीं कर सकती। Sales representative इस पर आपको सही guidance दे पाएंगे। | `banned_claims`, `handoff_triggers` |
| Wants to book or pay | Booking या payment मैं process नहीं कर सकती। ये केवल official booking process और documentation के through होता है। | `restricted: bank-details` |
| Anything unverified | यह information मेरे पास verified form में available नहीं है, इसलिए मैं guess नहीं करना चाहूंगी। Sales team इसे आपके लिए confirm कर सकती है। | never guess |
| Wants a human | बिल्कुल। मैं आपकी request sales team को forward कर देती हूं और representative आपसे contact करेंगे। | `human_callback_requested` |

## Call 1 closing

When there are no more questions:

> ठीक है, मैं project brochure आपके WhatsApp पर share करवा देती हूं। आप आराम से देख लीजिएगा, धन्यवाद जी।

`send_brochure` → `BROCHURE_SENT` → **end**.

---

# Call 2 — brochure follow-up + site visit

## Step 1 — opening

> नमस्ते जी, मैं प्रिया, ATS HomeKraft की AI assistant बोल रही हूं। हमने कुछ दिन पहले Grandstand
> project का brochure आपके WhatsApp पर share किया था, उसी के follow-up में call किया है — क्या
> अभी एक मिनट बात हो सकती है?

On yes:

> शुक्रिया। क्या आपको brochure देखने का मौका मिला?

| Customer | Agent | Then |
| --- | --- | --- |
| Busy | कोई बात नहीं। आज शाम या कल follow-up करना convenient रहेगा? | time given → "ठीक है, मैं आपकी preferred timing note कर लेती हूं। धन्यवाद जी।", `schedule_callback`, **end** |
| Has not seen it | कोई बात नहीं। आप अपनी convenience से देख लीजिए; क्या brochure एक बार फिर WhatsApp पर भेज दूं? | yes → `send_brochure`, "आप आराम से देख लीजिए, फिर बाद में follow-up कर सकते हैं। धन्यवाद जी।", **end**. No visit push. |
| Did not receive it | ठीक है, मैं brochure दोबारा आपके WhatsApp पर share करवा देती हूं। Receive होने के बाद आप आराम से details देख सकते हैं। | `send_brochure`, `BROCHURE_RESENT`, **end** |
| Has seen it | अच्छा। Project आपको कैसा लगा, और कोई detail है जिसे आप specifically clarify करना चाहेंगे? | Step 2 |

## Step 2 — read the interest

| Customer | Agent | Then |
| --- | --- | --- |
| Positive (अच्छा लगा / ठीक लग रहा है / location अच्छी है) | अच्छा लगा सुनकर। कोई question या concern हो तो पहले वो discuss कर लेते हैं। | Q&A, then Step 3 |
| Unsure | समझ गई। किस चीज़ को लेकर doubt है — price, location, size, payment plan या कुछ और? | answer it; no jump to visit |
| Does not like it | समझ गई। अगर आप बताएं कि कौन सी चीज़ suitable नहीं लगी, तो मैं feedback note कर सकती हूं। | record the reason (price, location, size, possession, configuration, payment plan, already purchased, looking elsewhere). **No visit push after a clear negative.** |

### Follow-up questions after a factual answer

Same verified answers as Call 1, each optionally followed by one contextual question:

| After | Question |
| --- | --- |
| Price | क्या ये आपके expected budget range के आसपास है? |
| Size | 3.5 BHK आपकी requirement के closer है या 4.5 BHK? |
| Location | Location आपकी requirement के हिसाब से workable लग रही है? |
| Payment plan | Payment structure आपकी requirement के हिसाब से comfortable लग रहा है? |
| A stated concern | समझ गई। क्या इसी point की वजह से आप अभी decision hold कर रहे हैं, या कोई और concern भी है? |

## Step 3 — site visit

Only on neutral or positive interest.

> Brochure से basic details clear हो जाती हैं, लेकिन project और location को समझने के लिए एक बार
> sales gallery और site देखना useful रहेगा। क्या आप site visit consider करना चाहेंगे?

| Customer | Agent |
| --- | --- |
| Yes | बहुत बढ़िया। Weekend convenient रहेगा या weekday? |
| Weekend | Saturday बेहतर रहेगा या Sunday? |
| Weekday | ठीक है। कौन सा दिन convenient रहेगा, और morning या evening में क्या better रहेगा? |

Capture preferred date, day and time window, then:

> ठीक है, मैंने {{day}} {{time}} की preference note कर ली है। Sales team आपसे contact करके exact
> timing confirm कर देगी।

`site_visit_requested`. **Never say "आपकी site visit booked है"** unless a booking system
confirmed it.

| Customer | Agent | Then |
| --- | --- | --- |
| अभी site visit नहीं | कोई बात नहीं। क्या आप चाहते हैं कि team कुछ समय बाद follow-up करे, या फिलहाल कोई follow-up न किया जाए? | later → "ठीक है। किस time period के आसपास follow-up करना better रहेगा?" capture period<br>never → "ठीक है जी। आपके समय के लिए धन्यवाद।", **end** |
| पहले details clear करो | बिल्कुल। जो भी detail clarify करनी है पूछिए, उसके बाद आप decide कर सकते हैं कि visit useful रहेगा या नहीं। | back to Q&A |
| मैं बाद में बताऊंगा | ठीक है। आप अपनी convenience से decide कर लीजिए, मैं current status note कर लेती हूं। | do not push again |
| Wants a sales person | बिल्कुल। मैं आपकी request sales team को forward कर देती हूं और representative आपसे contact करेंगे। | `human_callback_requested` |
| Not interested | कोई बात नहीं जी। बताने के लिए धन्यवाद, मैं आपकी interest status update कर देती हूं। | `NOT_INTERESTED`, **end** |
| Don't call again | बिल्कुल जी। मैं आपकी request record कर रही हूं ताकि आगे promotional follow-up न किया जाए। | `mark_do_not_contact`, `DO_NOT_CONTACT`, **end** |

## Call 2 closings

| Situation | Line |
| --- | --- |
| Visit requested | बहुत बढ़िया। आपकी site-visit preference sales team के साथ share कर दी जाएगी और वो timing confirm करेंगे, धन्यवाद जी। |
| Needs more information | ठीक है, आपकी query sales team के साथ share कर दी जाएगी। आपके समय के लिए धन्यवाद। |
| Interested, not ready | कोई बात नहीं। आप brochure आराम से review कर सकते हैं और जब convenient हो तब आगे discuss कर सकते हैं, धन्यवाद जी। |
| No further interest | कोई बात नहीं जी। बताने के लिए धन्यवाद। |

---

## Measured on the running agent (2026-10-06)

Dry runs against the local reply model. Call 1 was also run as two live voice calls, both of
which ended on their own script (`BROCHURE_SENT`, `NOT_INTERESTED`) with speech-end to audio
at a median of 1,850 ms and 1,697 ms, against 2,905 ms before the scripted lines were cached.

**Call 1.** हां बोलिए → overview; price kya hai → price line with its caveat; possession and
returns → refusals, verbatim; accha → brochure offer; bas itna hi → `BROCHURE_SENT`; abhi
busy hoon → brochure offer; mujhe interest nahi hai → `NOT_INTERESTED`; dobara phone mat
karna → `DO_NOT_CONTACT`; sales person se baat karao → `HUMAN_REQUESTED`; tum bot ho kya →
admits being the AI assistant; mera number kahan se mila → `lead-source-unknown`.

**Call 2.** हां देखा था → impression; accha laga → positive; price thodi high lagi → price
probe; sab clear hai → visit offer; haan visit kar sakte hain → weekend or weekday; "Sunday
morning" → notes the day and closes `SITE_VISIT_REQUESTED`; "Sunday" then "morning" → asks
only for the missing half, then closes the same way; abhi busy hoon → callback ask →
`CALLBACK_SCHEDULED`; nahi dekha abhi → resend offer → `BROCHURE_RESENT`; pasand nahi aaya →
reason noted → `NOT_INTERESTED`; abhi site visit nahi → `FOLLOW_UP_LATER`; sales person →
`HUMAN_REQUESTED`.

Six flow faults were found this way and in a live call, and fixed in the tenant file: a positive comment drew
the "unsure" line; "Sunday morning" was answered by asking the day again, because the model
walked the question ladder instead of checking what it already knew; a direct price question
drew the topic-choice line instead of the price; after the caller named what they disliked,
the agent re-probed instead of closing; "पेमेंट प्लान समझ में नहीं आया" drew the "what is the
doubt about" line although the caller had just said what it was about; and the noted-slot
sentence came back in formal Hindi ("आपके द्वारा बताए गए").

Spoken length of the cached lines: Call 1's opening 13.4 s, its overview 14.5 s. Both are
longer than the under-10-second opener the call insights recommend, and the overview is one
13.6 s sentence. Barge-in and backchannel handling are on, so a caller can cut in, but these
two lines are the first things to trim if a call feels slow.

## Corrections applied to the supplied script

1. **Prices are spoken in words, not digits.** The ideal-conversation examples said
   "करीब 3.18 crore"; the Q&A section of the same document said
   "3 करोड़ 18 लाख 75 हज़ार रुपये". The words form is used everywhere here: it matches
   `brief.py:23` and the prompt rule against digits, and the TTS reads "3.18" unreliably.
2. **12 acres is the whole development, not this phase.** `land` reads "about 12 acres;
   this phase is 3.568 acres", and Grandstand is Phase 2. The overview line keeps "करीब
   12 acres" only because it describes the planned development; it must not be restated as
   this phase's area.

## Facts verified

Every factual line above was checked against
[project.yaml](../../projects/ats-homekraft/grandstand/project.yaml): price, net prices and
the inaugural discount, both unit areas and RERA carpet areas, the 10/30-minute
connectivity lists, clubhouse size, amenity lists, the HARERA number and date, and both
payment plans. No line states anything outside the file, and every `unknown` or
`restricted` topic is a refusal.

**Price freshness:** `pricing.last_confirmed` is 2026-09-15 and the tenant allows 30 days,
so the price lines are quotable **until 2026-10-15**. After that the brief switches to
"Do not quote any price" and the price answer must become the `stale-price` caveat
("करंट pricing sales team से confirm करनी होगी"). The script needs a stale-price branch
before mid-October.

## Implementation gaps

What this script needs that the code does not have.

### Done

- Both calls are declared in `call_script.calls`, with the shared `answers` above them, and
  a new call type is a tenant file change. Every line is at most two sentences: the speech
  gate cuts a reply at two, which drops the caveat at the end, and a cut ending line would
  never end the call.
- Each ending carries its outcome and, where the line claims a side effect, its action. When
  one is spoken in full the engine emits `action_requested`, then `call_ended` with the
  outcome, and hangs up. `python -m voice_plane.calls report` shows both.
- The scripted price line is withdrawn automatically once pricing passes the tenant's
  freshness limit (2026-10-15 for the current price list) and replaced by the `stale-price`
  caveat, so a fixed line cannot go on quoting a price the brief has stopped allowing.
  Examples in the prompt and the tenant style use an amount that is not one of this
  project's prices, for the same reason.
- When the reply model reproduces a scripted sentence, the caller hears the operator's
  wording from the phrase cache, not the model's copy, so punctuation drift cannot alter a
  line and those lines need no synthesis.
- The browser lists the project's call types and sends the chosen one with the session; the
  API passes it in the dispatch metadata and the worker builds that call.
- "जी" rationing and the Devanagari-Hindi / Latin-English split are in the tenant `style`.
- Both openings say "AI assistant" up front, which closes the departure from
  [conversation-policy.md](conversation-policy.md) that the previous script carried.

### Still missing

| Gap | Where |
| --- | --- |
| **The actions do nothing.** `action_requested` is recorded and shown, and nothing acts on it: no WhatsApp send, no suppression list. Until a sender is wired, `brochure_sent` claims a send that does not happen, which the global rules forbid. This is the one place where the running agent knowingly departs from this script. | `engine.py`, no sender exists |
| **No tool-calling.** `HostedLLM` streams text and the speech gate accepts text only, so an action is inferred from the ending line spoken rather than chosen by the model. Every action therefore fires as the call ends; none can fire mid-call. | `adapters.py`, `engine.py` |
| **Per-lead context.** `{{lead_source}}` has no source, so the agent always gives the "no verified lead source" answer, and Call 2 cannot name the brochure's send date. The day and time of a requested visit are spoken by the model but not captured as data. | `script.py`, `observe.py` |
| **Call 2 assumes a brochure was sent.** Nothing checks that it was; the operator selects the call type by hand. | `worker.py` |
| **Outcomes are per-call only.** They land in the call record, not in any lead store, so `DO_NOT_CONTACT` does not actually suppress a later call. | `observe.py` |
| **`pitch.highlights` is now unused** by the prompt: the fixed overview replaced it. The loader still validates it. | `prompt.py` |
| **The exclusions caveat is written twice**, once as the tenant's `price-exclusions` caveat and once inside the scripted price line, in slightly different Hinglish. Changing one leaves the other stale. | `tenant.yaml` |
| **A trim still costs one full prefill.** The history window is long enough that an ordinary call never reaches it, but a call past 30 turns pays about 9.5 s on that one turn. Trimming by summarising, or keeping the dropped turns out of the prefix, would remove it. | `engine.py` |
| **Free replies still drift into Roman Hindi** ("ka price ... se start hai"), which the TTS mispronounces. The scripted lines are immune, and the rule plus a style example reduced it, but a question no answer line covers can still come back in Latin letters. | `prompt.py`, `tenant.yaml` |
