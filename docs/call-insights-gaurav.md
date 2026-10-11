# Call insights: how Gaurav sells (2026-10-02)

Source: four recordings from Gaurav, a Gurugram property salesperson. One is a 94-second voice note of his Grandstand pitch with no customer; three are real outbound calls (3 to 4.5 minutes, mono phone audio). The calls are for other products: pre-rented commercial on Golf Course Extension Road, and a re-engagement for phase 2 of a residential project. They were transcribed locally with the project's Gemma ASR; transcripts are not stored in this repository because they contain customer names and details. Timestamps below refer to the original files.

Customers in those calls did not agree to their audio being used, so only the voice note is used for voice cloning.

## What he does well

| Pattern | Example from the calls | What the agent should do |
| --- | --- | --- |
| **Short, personal opener** | "हां जी, गौरव बात कर रहा हूं गुड़गांव से… आई होप इज़ द राइट टाइम?" First name and city, then a permission check. | Open with name, reason, and "is this a good time?" in under 10 seconds. Leave the pitch for later. |
| **Reason tied to the caller** | "आपका रिस्पोंस आया था रिगार्डिंग प्रॉपर्टी", "आई होप यू रिमेंबर… आपसे मिला था" | State why we are calling *them* (their enquiry, the ad they answered). |
| **Discovery before pitch** | "मैं जान सकता हूं क्या रिक्वायरमेंट है, क्या एग्ज़ैक्टली प्लान कर रहे हैं?" | Ask about purpose (own use or investment), budget, and timeline before listing highlights. |
| **Remembers the objection** | "सबसे बड़ा चैलेंज जो आपको लग रहा था कि ओपन एरिया नहीं है… फेज़ टू में काफ़ी ओपन एरिया दिया है" | Keep what the caller objected to and answer it directly when it comes up. |
| **Directions by landmark, checked as he goes** | "गोल्फ़ कोर्स रोड आपने देखा हुआ है?… होटल हिल्टन के तुरंत बाद जो रेड लाइट आती है ना…" | Explain location step by step from landmarks the caller knows, confirming each one. |
| **Speaks in short chunks** | 3–6 second phrases; the caller says "हम्म" or "हां जी" in between. | One idea per sentence, then a pause. |
| **"Not now" handled gracefully** | Caller has no funds yet → "कब तक एक्सपेक्टेड है… कब फिर कनेक्ट कर सकते हैं?" → fixes "next week, around 2 October" and asks the ticket size. | Do not end on the first "no": ask once when to call back and the budget range, then thank and close. |
| **Alternative when over budget** | New phase is too expensive → offers resale in the delivered phase "अंडर थ्री सीआर". | Offer the closest option inside the caller's budget (another unit type, floor, or tower). |
| **Concrete next step, with a choice** | "वीकेंड पे या वीक डेज़ पे?", "एक बार साइट देख लो, गैलरी बनी हुई है" | Close on a site visit, offered as a choice of two times. |
| **Referral ask** | "कोई और हो तो डेफ़िनेटली आप सजेस्ट कर सकते हो" | One light referral line before ending. |

**Speaking style.** Fast (about 3.5 words per second), Gurugram/Delhi Hinglish with more English than the current persona: एक्चुअली, आई थिंक, रिगार्डिंग, रिक्वायरमेंट, डेफ़िनेटली, गो अहेड, टिकट साइज़. Frequent fillers: हां जी, ओके ओके, मतलब, देखो, अच्छा अच्छा. Warm and unhurried even when the customer declines.

## What the agent must not copy

- **Price predictions.** "सुपर स्ट्रक्चर पर 19 से ₹20,000 की आराम से रीसेल होगी" (call 2, about 2:45). This is an appreciation promise, which is in the tenant's `banned_claims`.
- **Talking down other developers.** "ATS में वो वाली क्वालिटी नहीं है" (call 2, about 2:10). The agent represents ATS HomeKraft, and must not disparage any developer.
- **Gendered address.** He uses भैया and सर. Keep the tenant rule: "जी", and no guessing gender.
- **Unsourced numbers.** He quotes rates and road widths from memory. The agent quotes only facts in the project file.

## Grandstand pitch vs `project.yaml`

| Gaurav says (voice note) | Project file | Action |
| --- | --- | --- |
| Sector 99A, Dwarka Expressway; 3.5 and 4.5 BHK; two apartments per floor | Same | None |
| Launch price "₹13,300 पर स्क्वेयर फ़ीट" (about 1:00) | ₹16,000 per sq ft, less a ₹1,000 inaugural discount (net ₹15,000) | **Confirm with the sales team** which is current. The agent will keep quoting the file. |
| "22 एकड़" as the biggest highlight (about 0:50; ASR may have misheard) | About 12 acres in total, this phase 3.568 acres | Listen to the clip. If he really says 22 acres, raise it with the sales team. |
| Entrance 200–300 m from Dwarka Expressway; low density; good green area | Only "on Dwarka Expressway" | Add with a document source if these hold. |
| Sales gallery on site in 99A; sample flat ready soon | Not present | Add with a source; needed for a site-visit close. |

## Proposed changes to the agent

In order of expected impact on how natural the call feels:

1. **Backchannels must not stop the agent.** Callers say "हम्म", "हां जी", "ओके" while Gaurav talks, and he keeps going. With `VAD_BARGE_IN_MS=200`, our agent stops on every one. Treat short (under ~600 ms) or backchannel-only speech as listening, not interruption.
2. **Shorter, discovery-first opener.** For example: "नमस्ते जी, मैं {agent} बात कर रहा हूं ATS HomeKraft से। आपने Grandstand के लिए इंक्वायरी की थी, क्या अभी दो मिनट बात हो सकती है?" Then, on yes: "अच्छा, आप अपने रहने के लिए देख रहे हैं या इन्वेस्टमेंट के लिए?" Pitch highlights only after that, matched to the answer.
3. **One soft follow-up on "not now"** (callback time and budget range) before the `decline` line. Today the call ends on the first no.
4. **Site-visit close with a two-option question.** Today the close promises a brochure and a callback.
5. **Landmark directions** in the project file (for example, distance from the Dwarka Expressway entrance and nearby known places), and an instruction to explain location one landmark at a time.
6. **Persona and register.** The tenant style describes a Chandigarh Tricity executive. Grandstand is in Gurugram, and Gaurav's register (more English, more fillers) fits Gurugram/NCR buyers better.
7. **A referral line** in the closing.

## Voice

Gaurav's voice was removed on 2026-10-05; the agent now speaks as प्रिया in Priya's recorded voice (`voices/priya.wav`). This note keeps only his selling patterns.
