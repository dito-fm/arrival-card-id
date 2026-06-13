---
description: Submit the Indonesia All Indonesia Arrival Card form for a traveler (and up to 9 companions) on https://allindonesia.imigrasi.go.id and retrieve the QR code. Required for all international travelers entering Indonesia via CGK/DPS/SUB/Batam since Sept 2025. Handles the React form, per-traveler health/quarantine subforms, custom checkbox, and visual captcha.
when_to_use: User asks to fill, submit, or "do" the Indonesian arrival card / e-CD / customs declaration before landing. Trip context typically has flight number, arrival date, and bag count.
---

# arrival-card-id — Indonesia All Indonesia Arrival Card

## What this does

Drives Playwright through https://allindonesia.imigrasi.go.id end-to-end:

1. Picks "Indonesian Citizen" (TODO: foreign citizen path not yet covered)
2. Fills Personal Info for primary + companions (passport, DOB, POB, gender, mobile, email)
3. Picks arrival date from form's allowed range
4. Fills Mode of Transport (AIR, port of entry, airline, flight number, commercial/charter)
5. Per-traveler Health + Quarantine modal (symptoms, country visited, animals/plants)
6. Global Customs (baggage count, dutiable goods, IMEI registration)
7. Ticks the styled-div consent checkbox
8. Submits → handles 4-digit visual captcha via OCR loop
9. Saves QR PNG + PDF to `output_dir`

## Required setup

**1. SOCKS tunnel through an Indonesian IP** (the form's CloudFront WAF blocks non-ID IPs):
```bash
ssh -fN -o ServerAliveInterval=30 -D 127.0.0.1:11080 maka-ts1
```
Verify: `curl --socks5 127.0.0.1:11080 https://ipinfo.io/ip` should show a `103.x` Indonesian IP.

**2. Traveler JSON files.** One per traveler, in this format (build from Atlas profile):
```json
{
    "full_name": "RADITYA PRADESHA WIBOWO",
    "passport": "X2402111",
    "passport_exp": "18/07/2033",
    "dob": "15/11/1991",
    "pob": "PALEMBANG",
    "gender": "MALE",
    "mobile": "8111336773",
    "email": "radityapw@gmail.com"
}
```
All dates DD/MM/YYYY. Mobile WITHOUT `+62` prefix. POB = city of birth (exact spelling). Gender = MALE or FEMALE (uppercase).

## How to run it

```bash
python3 ~/.openclaw/workspace/scripts/arrival_card_id.py \
  --primary /tmp/dito.json \
  --companion /tmp/dad.json \
  --companion /tmp/mom.json \
  --flight BR0237 \
  --arrival-date "29 MAY 2026" \
  --bags 5 \
  --airline "EVA AIR" \
  --port-of-entry SOEKARNO-HATTA \
  --air-transport-type COMMERCIAL \
  --countries-visited "UNITED STATES" \
  --carry-dutiable no \
  --imei no \
  --socks 127.0.0.1:11080 \
  --output-dir ~/.openclaw/agents/atlas/workspace/users/8472829701/trips/2026-05-chicago/
```

The script will pause at each captcha and write `/tmp/arrival_captcha_<N>.png`. You (or the Argos vision-OCR loop) must write the 4-digit answer to `/tmp/arrival_captcha_<N>.answer` within 120s.

## The captcha-OCR loop (Argos's job)

In Argos's flow: tail the script's stdout for a `captcha screenshot:` line, then:
1. Read the image at the printed path with the `image` tool (vision OCR)
2. Extract the 4 digits (prompt: "Read the 4 digits shown in this captcha. Reply with just the digits.")
3. Write to `/tmp/arrival_captcha_<N>.answer`
4. Loop if rejected (script retries up to `--captcha-max-retries`, default 4)

## Output

- `<output_dir>/arrival_card_summary_<timestamp>.png` — full-page summary (all 3 travelers)
- `<output_dir>/arrival_card_summary_<timestamp>.pdf` — A4 PDF of the summary page
- `<output_dir>/qr_lead_traveler_<timestamp>.png` — full-page QR detail page
- `<output_dir>/qr_card_<timestamp>.png` — **tight crop of just the QR card** (name + passport + date + QR + Card Number + Submitted badge + Download/Print buttons). This is the file to deliver to the user via Telegram — matches the visual style Dito approved 2026-05-29.
- stdout JSON with `summary_screenshot`, `summary_pdf`, `qr_screenshot`, `qr_card_screenshot`, `qr_info`, `url`, `body_tail`

The QR card is detected at runtime by walking up the DOM from the "Download Arrival Card" button until it finds the wrapper containing name + Submitted + Download. Then Playwright's clip-screenshot pulls just that region with 10px padding.

## Known limitations

- **Indonesian Citizen path only.** Foreign Citizen path is similar but needs separate testing.
- **CGK assumed.** Port of Entry defaults to SOEKARNO-HATTA; pass `--port-of-entry DENPASAR` etc. for other airports.
- **Step 4 flake (~30%).** Sometimes baggage field doesn't render immediately after Step 3 → Next. Script has 5x retry on that selector. If it still fails, rerun the whole script.
- **SOCKS tunnel can drop silently.** Use `ServerAliveInterval=30`. Script will fail loudly if tunnel dies mid-run.
- **No save/resume.** Form session is in-memory; any error means full re-run.
- **Captcha is fresh per submit attempt.** OCR must be quick (<120s) or session times out.

## Failure modes & recovery

| Symptom | Cause | Fix |
|---|---|---|
| `Step 4 never rendered` | Step 3 → Next race | Rerun script |
| `Consent click failed` | Form layout changed (cert div not at parent.children[0]) | Re-inspect DOM siblings, update `click_consent_checkbox` |
| `Incomplete Data` after Submit | Missing field on Step 4 (usually baggage or one of YN questions) | Check `/tmp/arrival_ambig_*.png` to see what's missing |
| `No captcha answer within Ns` | Argos OCR loop not running | Restart Argos's captcha-watcher process |
| HTTP 403/CloudFront error | SOCKS tunnel down or IP changed | Restart tunnel + verify `ipinfo.io/ip` shows `103.x` |

## Why this is non-trivial

The form is React-based with **no real `<input type="checkbox">`** for consent — it's a styled `<div>` whose first child is the clickable area. Inputs are all readonly with click handlers on parent divs (open custom pickers). Field IDs include a session-instance suffix that changes per page load. CloudFront WAF blocks non-Indonesian IPs.

Hard-won learnings live in `/home/openclaw/.openclaw/workspace/.learnings/ERRORS.md` (2026-05-29 entry).
