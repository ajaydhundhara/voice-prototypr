# CRM Screens

Status: checking mockups, drawn 2026-10-12, saved here 2026-10-13. Eleven desktop screens drawn in Figma to test the [CRM backend plan](../../specs/crm-backend.md) against what a salesperson would use. They are not the final design. What each screen shows, where its data comes from and what each control calls is in the [CRM screens spec](../../specs/crm-ui.md).

## Source file

The Figma file is the editable source. The images in this folder are a snapshot of it.

- File: [Sales CRM – screens for backend check](https://www.figma.com/design/68vOfE8Kml756ttdwW56XT)
- File key `68vOfE8Kml756ttdwW56XT`, page "CRM screens" (`0:1`)
- Each screen is a 1440 × 900 frame with a title above it and a "Backend this screen needs" note below it (endpoints, tables, gaps found).

| Image | Screen | Screen frame | Note frame |
|---|---|---|---|
| [01-pipeline.png](01-pipeline.png) | 01 Pipeline | `2:2` | `2:207` |
| [02-lead-detail.png](02-lead-detail.png) | 02 Lead detail | `2:218` | `2:473` |
| [03-whatsapp-inbox.png](03-whatsapp-inbox.png) | 03 WhatsApp inbox | `2:484` | `2:716` |
| [04-ai-inbox.png](04-ai-inbox.png) | 04 AI inbox | `3:171` | `3:371` |
| [05-live-call.png](05-live-call.png) | 05 Live call | `3:382` | `3:549` |
| [06-my-day.png](06-my-day.png) | 06 My day | `3:560` | `3:738` |
| [07-enquiries-and-ad-sources.png](07-enquiries-and-ad-sources.png) | 07 Enquiries and ad sources | `4:321` | `4:503` |
| [08-projects-and-materials.png](08-projects-and-materials.png) | 08 Projects and materials | `4:514` | `4:694` |
| [09-settings-ai-controls.png](09-settings-ai-controls.png) | 09 Settings · AI controls | `4:705` | `4:886` |
| [10-settings-team-and-channels.png](10-settings-team-and-channels.png) | 10 Settings · team and channels | `4:897` | `4:1110` |
| [11-reports.png](11-reports.png) | 11 Reports | `4:1121` | `4:1290` |

Local components in the file, used by every screen:

| Component | Node | Use |
|---|---|---|
| nav, navOn | `1:2`, `1:7` | Sidebar item, and the selected one |
| btn, btn2, btnBad, btnQ | `1:12`, `1:14`, `1:16`, `1:18` | Main button, secondary button, destructive button, text link |
| chip, chipBlue, chipOk, chipWarn, chipBad, chipAi | `1:20`, `1:22`, `1:24`, `1:26`, `1:28`, `1:30` | Status labels: neutral, information, good, needs a person, failed or blocked, produced by the AI |
| avatar | `1:32` | Initials in a circle |

Text is set in Inter. Inter has no Devanagari letters, so the Hinglish lines on the screens are drawn in a fallback font; the web app needs a font that covers both scripts.

## What is in the images

Each image is one screen frame at twice its size (2880 × 1800), rendered through the Figma connection on 2026-10-13. The title above each frame and the note below it are not in the image; the content of every note is recorded under its screen in the [CRM screens spec](../../specs/crm-ui.md).

All names, phone numbers, email addresses and figures on the screens are invented. The project facts shown on screen 08 are sample rows, not a source of facts about any project.

## What could not be saved here

- **The native Figma file.** The connection used to draw the screens cannot export a `.fig` file. To keep one in the repository, open the file in Figma, choose File, then Save local copy, and put the result in this folder as `sales-crm-screens.fig`.
- **Vector copies.** SVG exports of whole screens were too large to return through the connection, so only PNG images are kept.

## Updating the images

After a screen changes in Figma, render its frame again at scale 2 and replace the image of the same name. Through the Figma connection that is one call per frame: `(await figma.getNodeByIdAsync('<screen frame id>')).screenshot({ scale: 2 })`. From the Figma app it is Export on the frame, PNG at 2x. Update the matching section of the screens spec in the same change.
