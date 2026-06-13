# arrival-card-id

Automates filling and submitting the **Indonesia All Indonesia Arrival Card** (also known as e-CD / Electronic Customs Declaration) at [allindonesia.imigrasi.go.id](https://allindonesia.imigrasi.go.id).

Required for all international travelers entering Indonesia via CGK, DPS, SUB, Batam, and other airports since September 2025.

## What it does

1. Navigates the React-based form automatically via Playwright
2. Fills in passenger details (passport, DOB, flight info, customs declaration)
3. Handles the custom styled-div consent checkbox
4. Solves the 4-digit visual captcha (OCR loop)
5. Outputs the QR code as a PNG + PDF

## Prerequisites

**Python packages:**
```bash
pip install playwright pillow pytesseract requests
playwright install chromium
```

**Tesseract OCR** (for captcha solving):
```bash
# macOS
brew install tesseract

# Ubuntu/Debian
sudo apt install tesseract-ocr
```

**Indonesian IP required** — the form's CloudFront WAF blocks non-Indonesian IPs. Options:
- VPN with an Indonesian server (e.g. Mullvad, NordVPN with ID server)
- SSH SOCKS tunnel through an Indonesian VPS: `ssh -fN -D 127.0.0.1:11080 your-id-vps`

## Usage

### Single traveler
```bash
python3 arrival_card_id.py \
  --primary traveler.json \
  --flight GA123 \
  --arrival-date "20 JUN 2026" \
  --bags 2 \
  --airline "GARUDA INDONESIA" \
  --port-of-entry SOEKARNO-HATTA \
  --air-transport-type COMMERCIAL \
  --countries-visited "SINGAPORE" \
  --carry-dutiable no \
  --imei no \
  --socks 127.0.0.1:11080 \
  --output-dir ./output/
```

### With companions (up to 9)
```bash
python3 arrival_card_id.py \
  --primary me.json \
  --companion spouse.json \
  --companion child.json \
  --flight SQ123 \
  --arrival-date "20 JUN 2026" \
  --bags 5 \
  --airline "SINGAPORE AIRLINES" \
  --port-of-entry SOEKARNO-HATTA \
  --air-transport-type COMMERCIAL \
  --countries-visited "SINGAPORE" \
  --carry-dutiable no \
  --imei no \
  --socks 127.0.0.1:11080 \
  --output-dir ./output/
```

### Traveler JSON format
```json
{
    "full_name": "BUDI SANTOSO",
    "passport": "A1234567",
    "passport_exp": "01/01/2030",
    "dob": "15/08/1985",
    "pob": "JAKARTA",
    "gender": "MALE",
    "mobile": "81234567890",
    "email": "budi@example.com"
}
```

**Notes:**
- All dates in `DD/MM/YYYY` format
- `mobile` WITHOUT `+62` prefix
- `pob` = city of birth in ALL CAPS
- `gender` = `MALE` or `FEMALE` (uppercase)

## Output files

| File | Description |
|------|-------------|
| `qr_card_<timestamp>.png` | **QR card crop** — name, passport, date, QR code. Share this with immigration. |
| `arrival_card_summary_<timestamp>.png` | Full summary page screenshot |
| `arrival_card_summary_<timestamp>.pdf` | A4 PDF of the summary |
| `qr_lead_traveler_<timestamp>.png` | Full QR detail page |

## Common issues

| Symptom | Fix |
|---------|-----|
| `CloudFront 403` | Your IP isn't Indonesian — check VPN/SOCKS tunnel |
| `Step 4 never rendered` | Rerun the script (known ~30% flake on baggage field) |
| `No captcha answer within Ns` | Captcha must be solved within 120s — run script interactively |
| `Incomplete Data` after submit | Check `/tmp/arrival_ambig_*.png` to see what field is missing |

## Manual captcha solving

The script pauses at captcha and writes the image to `/tmp/arrival_captcha_N.png`. To solve manually:
1. Open the image
2. Write the 4-digit answer to `/tmp/arrival_captcha_N.answer`
3. The script will read it and continue

## Port of entry codes

| Airport | Code |
|---------|------|
| Soekarno-Hatta (Jakarta) | `SOEKARNO-HATTA` |
| Ngurah Rai (Bali) | `DENPASAR` |
| Juanda (Surabaya) | `JUANDA` |
| Batam | `BATAM` |

## License

MIT
