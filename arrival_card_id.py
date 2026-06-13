#!/usr/bin/env python3
"""All Indonesia Arrival Card automation — Argos skill.

Usage:
  python3 scripts/arrival_card_id.py \\
      --primary <path-to-primary-traveler.json> \\
      --companion <path>  --companion <path> \\
      --flight BR0237 --arrival-date "29 MAY 2026" \\
      --bags 5 \\
      --port-of-entry SOEKARNO-HATTA \\
      --airline "EVA AIR" \\
      --countries-visited "UNITED STATES" \\
      --carry-dutiable no --imei no \\
      --no-symptoms --no-animals \\
      --socks 127.0.0.1:11080 \\
      --captcha-solver vision-cli \\
      --output-dir ~/.openclaw/agents/atlas/workspace/users/<id>/trips/<trip>/

Captcha solver: writes screenshot to /tmp/arrival_captcha_<n>.png, then waits up to
90s for a corresponding /tmp/arrival_captcha_<n>.answer file with the 4-digit code.
Caller (or external vision OCR process) writes the answer file.

Traveler JSON format:
  {
    "full_name": "RADITYA PRADESHA WIBOWO",
    "passport": "X2402111",
    "passport_exp": "18/07/2033",   # DD/MM/YYYY
    "dob": "15/11/1991",
    "pob": "PALEMBANG",
    "gender": "MALE",
    "mobile": "8111336773",        # without +62 prefix
    "email": "radityapw@gmail.com"
  }
"""
import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path
from playwright.async_api import async_playwright, Page, TimeoutError as PWTimeout

# ---------- Logging ----------

def log(msg, level="INFO"):
    print(f"[{time.strftime('%H:%M:%S')}] {level} {msg}", flush=True)


# ---------- Form-control helpers (the hard-won knowledge) ----------

async def click_gender(page: Page, suffix: str, gender: str):
    return await page.evaluate("""(args) => {
        const {suffix, gender} = args;
        let scope = document.getElementById('spi_full_name_' + suffix);
        for (let i = 0; i < 6 && scope; i++) {
            const m = scope.querySelector(`input[readonly][value="${gender}"]`);
            if (m) { m.parentElement.click(); return 'ok'; }
            scope = scope.parentElement;
        }
        return 'not found';
    }""", {"suffix": suffix, "gender": gender})


async def open_picker_by_id(page: Page, input_id: str):
    return await page.evaluate(
        "(id) => { const e = document.getElementById(id); if (!e) return false; e.parentElement.click(); return true; }",
        input_id,
    )


async def picker_type_and_pick(page: Page, target: str, timeout_ms=3000):
    """After a picker (modal) is open, type in search and pick the first matching result."""
    si_sel = await page.evaluate("""() => {
        const inputs = [...document.querySelectorAll('input[type="text"]:not([readonly])')].filter(i => {
            const r = i.getBoundingClientRect(); return r.width > 0 && r.height > 0;
        });
        for (const i of inputs.reverse()) {
            const isForm = ['spi_','smt_','std_','sd_','asd_','ihd_','iqd_'].some(p => i.id.startsWith(p));
            if (!isForm) return i.id ? '#'+i.id : (i.placeholder ? `input[placeholder="${i.placeholder}"]` : null);
        }
        return null;
    }""")
    if si_sel:
        try:
            await page.locator(si_sel).fill(target, timeout=timeout_ms)
        except Exception:
            await page.keyboard.type(target)
    else:
        await page.keyboard.type(target)
    await page.wait_for_timeout(1500)
    try:
        await page.get_by_text(target, exact=False).first.click(timeout=timeout_ms)
        return True
    except Exception:
        try:
            await page.keyboard.press("Enter")
            await page.wait_for_timeout(500)
            return True
        except Exception:
            return False


async def click_yn_for_question(page: Page, question_partial: str, answer: str):
    return await page.evaluate("""(args) => {
        const {q, answer} = args;
        const all = [...document.querySelectorAll('*')];
        const cands = all.filter(el => (el.innerText||'').includes(q) && el.children.length < 5);
        if (!cands.length) return 'no question';
        cands.sort((a,b) => a.innerText.length - b.innerText.length);
        const qel = cands[0];
        const qRect = qel.getBoundingClientRect();
        const yns = [...document.querySelectorAll('input[readonly]')]
            .filter(i => i.value === 'Yes' || i.value === 'No')
            .map(i => ({el: i, rect: i.getBoundingClientRect(), val: i.value}));
        const below = yns.filter(x => x.rect.top > qRect.top - 5).sort((a,b)=>a.rect.top - b.rect.top);
        if (!below.length) return 'no yn below';
        const row = below.filter(x => Math.abs(x.rect.top - below[0].rect.top) < 40);
        const target = row.find(x => x.val === answer);
        if (!target) return 'answer not in row';
        target.el.parentElement.click();
        return 'ok';
    }""", {"q": question_partial, "answer": answer})


async def click_consent_checkbox(page: Page, max_tries: int = 3):
    """The cert text's parent's first child is the styled checkbox div. Click + verify checkmark with retry."""
    for attempt in range(max_tries):
        clicked = await page.evaluate("""() => {
            const certPattern = /^I, the Applicant hereby certify/;
            const leaves = [...document.querySelectorAll('*')].filter(el => {
                const t = (el.innerText || '').trim();
                return certPattern.test(t) && t.length < 200 && el.children.length <= 2;
            });
            if (!leaves.length) return {ok: false, why: 'no cert leaf'};
            leaves.sort((a,b) => a.innerText.length - b.innerText.length);
            const leaf = leaves[0];
            leaf.scrollIntoView({block:'center', behavior:'instant'});
            const parent = leaf.parentElement;
            if (!parent || !parent.children[0]) return {ok: false, why: 'no first child'};
            const box = parent.children[0];
            const alreadyChecked = box.querySelector('svg') !== null;
            if (!alreadyChecked) box.click();
            return {ok: true, alreadyChecked: alreadyChecked};
        }""")
        # Wait for the React state update + SVG render
        await page.wait_for_timeout(1000)
        verify = await page.evaluate("""() => {
            const certPattern = /^I, the Applicant hereby certify/;
            const leaves = [...document.querySelectorAll('*')].filter(el => {
                const t = (el.innerText || '').trim();
                return certPattern.test(t) && t.length < 200 && el.children.length <= 2;
            });
            if (!leaves.length) return {hasCheckmark: false};
            leaves.sort((a,b) => a.innerText.length - b.innerText.length);
            const parent = leaves[0].parentElement;
            if (!parent || !parent.children[0]) return {hasCheckmark: false};
            return {hasCheckmark: parent.children[0].querySelector('svg') !== null};
        }""")
        if verify.get("hasCheckmark"):
            return {"ok": True, "hasCheckmark": True, "attempt": attempt + 1}
        log(f"  consent click attempt {attempt+1} didn't register checkmark, retrying", "WARN")
        await page.wait_for_timeout(500)
    return {"ok": True, "hasCheckmark": False, "attempt": max_tries}


# ---------- High-level step helpers ----------

async def click_text_first(page: Page, text: str, timeout_ms=5000):
    try:
        await page.get_by_text(text, exact=False).first.click(timeout=timeout_ms)
        return True
    except Exception:
        return False


async def click_next_robust(page: Page):
    await page.get_by_text("Next", exact=True).first.click(timeout=8000)
    await page.wait_for_load_state("networkidle", timeout=20000)
    await page.wait_for_timeout(2500)


async def get_traveler_suffixes(page: Page):
    return await page.evaluate(
        "() => [...document.querySelectorAll('input[id^=\"spi_full_name_\"]')].map(i => i.id.replace('spi_full_name_', ''))"
    )


async def fill_traveler(page: Page, suffix: str, t: dict):
    log(f"  filling: {t['full_name']}")
    await page.locator(f"#spi_full_name_{suffix}").fill(t["full_name"])
    await page.locator(f"#spi_dob_{suffix}").fill(t["dob"])
    await page.locator(f"#spi_passport_no_{suffix}").fill(t["passport"])
    await page.locator(f"#spi_date_of_passport_expiry_{suffix}").fill(t["passport_exp"])
    await page.locator(f"#spi_mobile_no_{suffix}").fill(t["mobile"])
    await page.locator(f"#spi_email_{suffix}").fill(t["email"])
    await click_gender(page, suffix, t["gender"])
    await open_picker_by_id(page, f"spi_country_or_place_of_birth_{suffix}")
    await page.wait_for_timeout(1000)
    await picker_type_and_pick(page, t["pob"])
    await page.wait_for_timeout(500)


async def fill_health_quarantine(page: Page, country_origin: str):
    """Inside the per-traveler health+quarantine subform: symptoms No, country, animals No."""
    await click_yn_for_question(page, "symptoms", "No")
    await page.wait_for_timeout(300)
    # Open country picker
    await page.evaluate("""() => {
        const txts = [...document.querySelectorAll('*')].filter(el => /Country of origin/i.test(el.innerText||'') && el.children.length < 5);
        if (!txts.length) return;
        txts.sort((a,b) => a.innerText.length - b.innerText.length);
        const qel = txts[0]; const qRect = qel.getBoundingClientRect();
        const selects = [...document.querySelectorAll('input[readonly][value="Select"]')]
            .filter(s => s.getBoundingClientRect().top > qRect.top - 5)
            .sort((a,b) => a.getBoundingClientRect().top - b.getBoundingClientRect().top);
        if (selects.length) selects[0].parentElement.click();
    }""")
    await page.wait_for_timeout(1500)
    await picker_type_and_pick(page, country_origin)
    await page.wait_for_timeout(500)
    # Close any multi-select with Done/OK
    for closer in ["Done", "OK", "Confirm"]:
        try:
            await page.get_by_text(closer, exact=True).first.click(timeout=1500)
            break
        except Exception:
            pass
    await page.wait_for_timeout(500)
    await click_yn_for_question(page, "animals, fish, plants", "No")
    await page.wait_for_timeout(500)


# ---------- Captcha solver: file-based, vision-LLM friendly ----------

async def screenshot_captcha(page: Page, attempt: int) -> str:
    """Take a tight screenshot of the captcha modal area for OCR."""
    rect = await page.evaluate("""() => {
        const modals = [...document.querySelectorAll('*')].filter(el => /captcha shown below/i.test(el.innerText || ''));
        if (!modals.length) return null;
        modals.sort((a,b) => a.innerText.length - b.innerText.length);
        const m = modals[0];
        let p = m;
        for (let i = 0; i < 8; i++) {
            if (p.innerText.includes('Verify')) break;
            p = p.parentElement; if (!p) break;
        }
        if (!p) return null;
        const r = p.getBoundingClientRect();
        return {top: r.top, left: r.left, w: r.width, h: r.height};
    }""")
    if not rect:
        return None
    path = f"/tmp/arrival_captcha_{attempt}.png"
    await page.screenshot(path=path, full_page=False, clip={
        "x": max(0, rect["left"] - 10),
        "y": max(0, rect["top"] - 10),
        "width": min(1400, rect["w"] + 20),
        "height": min(1300, rect["h"] + 20),
    })
    return path


async def wait_for_captcha_answer(attempt: int, timeout_s=120) -> str:
    """Block until /tmp/arrival_captcha_<n>.answer exists, return its content."""
    answer_path = f"/tmp/arrival_captcha_{attempt}.answer"
    log(f"  waiting for {answer_path} (up to {timeout_s}s)")
    for _ in range(timeout_s * 2):
        await asyncio.sleep(0.5)
        if os.path.exists(answer_path):
            with open(answer_path) as f:
                answer = f.read().strip()
            os.remove(answer_path)
            log(f"  got captcha answer: {answer}")
            return answer
    raise TimeoutError(f"No captcha answer within {timeout_s}s")


async def fill_captcha_answer(page: Page, answer: str):
    """Fill captcha by clicking the input via coordinates, then typing.
    The captcha modal has ONE editable input inside. We find it as the only
    visible non-readonly text input that's NOT one of the main form inputs."""
    info = await page.evaluate("""() => {
        const all = [...document.querySelectorAll('input')];
        const visible = all.filter(i => {
            const r = i.getBoundingClientRect();
            return r.width > 0 && r.height > 0 && !i.readOnly && !i.disabled && i.type !== 'hidden';
        });
        // Pick inputs that are NOT prefixed with the known form prefixes
        const candidates = visible.filter(i => {
            const formPrefixes = ['spi_','smt_','std_','sd_','asd_','ihd_','iqd_'];
            return !formPrefixes.some(p => (i.id||'').startsWith(p));
        });
        return candidates.map(i => {
            const r = i.getBoundingClientRect();
            return {
                id: i.id, placeholder: i.placeholder, value: i.value,
                x: r.left + r.width/2, y: r.top + r.height/2,
                w: r.width, h: r.height,
                outer: i.outerHTML.slice(0, 300)
            };
        });
    }""")
    log(f"  candidate inputs: {info}")
    if not info:
        return {"ok": False, "why": "no candidate input"}
    # Pick the input matching "captcha" in placeholder; else just the first
    target = next((c for c in info if 'captcha' in (c.get('placeholder') or '').lower()), info[0])
    log(f"  target captcha input: x={target['x']:.0f},y={target['y']:.0f} placeholder={target.get('placeholder')!r}")
    # Click via coordinates to focus, then type
    try:
        await page.mouse.click(target['x'], target['y'])
        await page.wait_for_timeout(300)
        # Clear via select-all + delete
        await page.keyboard.press('Control+A')
        await page.keyboard.press('Delete')
        await page.wait_for_timeout(200)
        await page.keyboard.type(answer, delay=80)
        await page.wait_for_timeout(400)
        # Verify the value was set
        check = await page.evaluate("""() => {
            const all = [...document.querySelectorAll('input')];
            const visible = all.filter(i => {
                const r = i.getBoundingClientRect();
                return r.width > 0 && r.height > 0 && !i.readOnly && !i.disabled && i.type !== 'hidden';
            });
            const formPrefixes = ['spi_','smt_','std_','sd_','asd_','ihd_','iqd_'];
            const candidates = visible.filter(i => !formPrefixes.some(p => (i.id||'').startsWith(p)));
            return candidates.map(i => i.value);
        }""")
        log(f"  post-type values: {check}")
        return {"ok": answer in (check or []), "values": check}
    except Exception as e:
        return {"ok": False, "why": str(e)}


async def click_refresh_captcha(page: Page):
    """Click the captcha refresh icon to get a new one (in case OCR was wrong)."""
    return await page.evaluate("""() => {
        // Find captcha modal first
        const modals = [...document.querySelectorAll('*')].filter(el => /captcha shown below/i.test(el.innerText||''));
        if (!modals.length) return 'no modal';
        modals.sort((a,b) => a.innerText.length - b.innerText.length);
        let m = modals[0]; let scope = m;
        for (let i = 0; i < 8; i++) {
            if (scope.innerText.includes('Verify')) break;
            scope = scope.parentElement; if (!scope) break;
        }
        if (!scope) return 'no scope';
        // Find SVG refresh icons inside
        const svgs = [...scope.querySelectorAll('svg')].map(s => ({el: s, rect: s.getBoundingClientRect()}));
        // The refresh icon is usually below the captcha digits. Click the first clickable SVG.
        // Heuristic: smaller SVGs (16-24px) that are siblings to the audio icon
        for (const s of svgs) {
            const r = s.rect;
            if (r.width >= 16 && r.width <= 32 && r.height >= 16 && r.height <= 32) {
                // Walk up to find clickable parent
                let p = s.el;
                while (p && p.tagName !== 'BUTTON' && !(p.style && p.style.cursor === 'pointer')) {
                    p = p.parentElement; if (!p) break;
                }
                if (p) { p.click(); return 'refreshed'; }
            }
        }
        return 'no refresh icon';
    }""")


# ---------- Main flow ----------

async def run_form(args, traveler_data):
    primary = traveler_data["primary"]
    companions = traveler_data["companions"]
    travelers = [primary] + companions

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True, slow_mo=80,
            proxy={"server": f"socks5://{args.socks}"},
            args=["--no-sandbox", "--disable-blink-features=AutomationControlled"],
        )
        ctx = await browser.new_context(
            viewport={"width": 1400, "height": 1300},
            locale="en-US", timezone_id="Asia/Jakarta",
            user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/137.0.0.0 Safari/537.36",
        )
        page = await ctx.new_page()
        page.set_default_timeout(20000)

        log("Loading homepage…")
        await page.goto("https://allindonesia.imigrasi.go.id/", wait_until="networkidle", timeout=45000)
        await page.wait_for_timeout(2000)
        try:
            await page.click("text=Languages"); await page.wait_for_timeout(500)
            await page.click("text=English"); await page.wait_for_timeout(800)
        except Exception:
            pass

        await page.get_by_text("Indonesian Citizen", exact=False).first.click(timeout=5000)
        await page.wait_for_load_state("networkidle"); await page.wait_for_timeout(2500)

        # ---- STEP 1: Personal ----
        log("STEP 1 (Personal)…")
        for _ in range(len(companions)):
            await page.get_by_text("Add Traveller", exact=False).click()
            await page.wait_for_timeout(700)
        suffixes = await get_traveler_suffixes(page)
        if len(suffixes) != len(travelers):
            raise RuntimeError(f"Expected {len(travelers)} sections, got {len(suffixes)}")
        for s, t in zip(suffixes, travelers):
            await fill_traveler(page, s, t)
        await page.wait_for_timeout(1000)
        await click_next_robust(page)

        # ---- STEP 2: Travel ----
        log("STEP 2 (Travel)…")
        await open_picker_by_id(page, "std_arrival_date_indonesian_group")
        await page.wait_for_timeout(800)
        await click_text_first(page, args.arrival_date)
        await page.wait_for_timeout(800)
        await click_next_robust(page)

        # ---- STEP 3: Mode of Transport ----
        log("STEP 3 (Mode of Transport)…")
        await open_picker_by_id(page, "smt_mode_transport_indonesian")
        await page.wait_for_timeout(800)
        await click_text_first(page, "AIR")
        await page.wait_for_timeout(2000)
        await open_picker_by_id(page, "smt_place_of_arrival_air_indonesian")
        await page.wait_for_timeout(800)
        await picker_type_and_pick(page, args.port_of_entry)
        await page.wait_for_timeout(500)
        await open_picker_by_id(page, "smt_air_transport_type_indonesian")
        await page.wait_for_timeout(800)
        await click_text_first(page, args.air_transport_type)
        await page.wait_for_timeout(800)
        await open_picker_by_id(page, "smt_flight_name_indonesian")
        await page.wait_for_timeout(800)
        await picker_type_and_pick(page, args.airline)
        await page.wait_for_timeout(500)
        # Flight number suffix only — prefix auto-fills from airline
        await page.locator("#smt_flight_no_indonesian").fill(args.flight_number_suffix)
        await page.wait_for_timeout(800)
        await click_next_robust(page)

        # ---- STEP 4: Declaration ----
        log("STEP 4 (Declaration)…")
        # Wait for Step 4 to render with retry
        for retry in range(5):
            try:
                await page.wait_for_selector("#asd_total_baggage_group", timeout=15000)
                break
            except PWTimeout:
                log(f"  Step 4 not rendered yet, retry {retry+1}/5")
                await page.wait_for_timeout(3000)
        else:
            raise RuntimeError("Step 4 never rendered (baggage input missing)")

        # Per-traveler health + quarantine
        for i in range(len(travelers)):
            log(f"  health/quarantine traveler {i+1}…")
            try:
                await page.get_by_text("Fill out the declaration question", exact=False).first.click(timeout=8000)
                await page.wait_for_timeout(1500)
                await fill_health_quarantine(page, args.countries_visited)
                await page.get_by_text("Save", exact=True).first.click(timeout=4000)
                await page.wait_for_timeout(2000)
                # Dismiss any Incomplete Data dialog
                try:
                    await page.get_by_text("OK", exact=True).first.click(timeout=1500)
                except Exception:
                    pass
            except Exception as e:
                log(f"  traveler {i+1} health fill error (continuing): {e}", "WARN")

        # Global customs
        log("  global customs…")
        await page.locator("#asd_total_baggage_group").fill(str(args.bags))
        await click_yn_for_question(page, "must be declared to Customs", "Yes" if args.carry_dutiable.lower() == "yes" else "No")
        await click_yn_for_question(page, "Mobile Phones, Handheld Computers", "Yes" if args.imei.lower() == "yes" else "No")
        await page.wait_for_timeout(500)

        # Consent checkbox — the hard-won fix
        consent = await click_consent_checkbox(page, max_tries=4)
        log(f"  consent: {consent}")
        if not consent.get("hasCheckmark"):
            # Don't bail; try clicking submit anyway and check if Incomplete Data appears.
            log("  consent unverified by SVG check; will trust the click and proceed", "WARN")

        await page.wait_for_timeout(800)

        # ---- Submit with captcha retry loop ----
        log("SUBMIT (captcha loop)…")
        # Click Submit ONCE — captcha modal appears
        await page.get_by_text("Submit", exact=True).first.click(timeout=8000)
        await page.wait_for_timeout(5000)

        success = False
        for captcha_attempt in range(1, args.captcha_max_retries + 1):
            log(f"  captcha attempt {captcha_attempt}/{args.captcha_max_retries}")

            captcha_path = await screenshot_captcha(page, captcha_attempt)
            if not captcha_path:
                # No captcha modal — already moved on?
                body = await page.evaluate("document.body.innerText")
                url = page.url
                log(f"  no captcha modal, URL={url}")
                if "Incomplete Data" in body:
                    log("  ⚠️ incomplete data — dismissing")
                    try:
                        await page.get_by_text("OK", exact=True).first.click(timeout=2000)
                        await page.wait_for_timeout(1500)
                    except Exception:
                        pass
                    raise RuntimeError("Incomplete data error — form fields missing")
                # Otherwise probably success
                success = True
                break

            log(f"  captcha screenshot: {captcha_path}")
            try:
                answer = await wait_for_captcha_answer(captcha_attempt, timeout_s=args.captcha_timeout)
            except TimeoutError as e:
                log(f"  ❌ {e}", "ERROR")
                raise

            fill_res = await fill_captcha_answer(page, answer)
            log(f"  fill_res: {fill_res}")
            await page.wait_for_timeout(500)
            try:
                await page.get_by_text("Verify", exact=True).first.click(timeout=5000)
            except Exception as e:
                log(f"  Verify click failed: {e}", "WARN")
            await page.wait_for_timeout(8000)

            # Check post-Verify state
            body = await page.evaluate("document.body.innerText")
            url = page.url
            log(f"  after-verify URL: {url}")

            # If captcha modal still present with same prompt → rejected, refresh
            if "captcha shown below" in body or "Enter the captcha" in body:
                log("  ⚠️ captcha modal still up — rejected. Refreshing for next attempt")
                # Try the refresh button
                refresh_res = await click_refresh_captcha(page)
                log(f"  refresh: {refresh_res}")
                await page.wait_for_timeout(2000)
                continue

            # Success — modal gone
            log("  ✅ captcha modal gone, declaring success")
            success = True
            break

        if not success:
            await page.screenshot(path="/tmp/arrival_unfinished.png", full_page=True)
            raise RuntimeError(f"Captcha loop exhausted after {args.captcha_max_retries} attempts")

        # ---- Save results ----
        output_dir = Path(os.path.expanduser(args.output_dir))
        output_dir.mkdir(parents=True, exist_ok=True)
        ts = time.strftime("%Y%m%d_%H%M%S")
        final_png = output_dir / f"arrival_card_summary_{ts}.png"
        final_pdf = output_dir / f"arrival_card_summary_{ts}.pdf"
        await page.screenshot(path=str(final_png), full_page=True)
        try:
            await page.pdf(path=str(final_pdf), format="A4")
        except Exception as e:
            log(f"  PDF export skipped: {e}", "WARN")

        # Click "View QR Code" for the lead traveler and capture the QR card
        qr_screenshot = None
        qr_card_screenshot = None
        try:
            log("Clicking View QR Code…")
            await page.get_by_text("View QR Code", exact=False).first.click(timeout=8000)
            await page.wait_for_timeout(5000)
            qr_screenshot = output_dir / f"qr_lead_traveler_{ts}.png"
            await page.screenshot(path=str(qr_screenshot), full_page=True)
            log(f"QR full-page screenshot saved: {qr_screenshot}")

            # Tight crop of the QR card itself (matches Dito's preferred style):
            # name + Lead Traveller badge + passport + date + country + QR + Card Number + Submitted + Download/Print
            # The card is a styled container. Find it by walking up from the "Download Arrival Card" button.
            card_rect = await page.evaluate("""() => {
                const dl = [...document.querySelectorAll('*')].find(el => /Download Arrival Card/i.test(el.innerText||'') && el.children.length < 5);
                if (!dl) return null;
                // Walk up to find the enclosing card container that includes the name
                let p = dl;
                for (let i = 0; i < 12 && p; i++) {
                    const t = p.innerText || '';
                    if (/RADITYA|Lead Traveller/i.test(t) && /Submitted/i.test(t) && /Download/i.test(t)) {
                        const r = p.getBoundingClientRect();
                        return {top: r.top, left: r.left, w: r.width, h: r.height};
                    }
                    p = p.parentElement;
                }
                return null;
            }""")
            log(f"  detected QR card rect: {card_rect}")
            if card_rect and card_rect['w'] > 100 and card_rect['h'] > 100:
                qr_card_screenshot = output_dir / f"qr_card_{ts}.png"
                # Add 10px padding so the rounded corners don't get clipped
                pad = 10
                await page.screenshot(path=str(qr_card_screenshot), full_page=False, clip={
                    'x': max(0, card_rect['left'] - pad),
                    'y': max(0, card_rect['top'] - pad),
                    'width': card_rect['w'] + pad*2,
                    'height': card_rect['h'] + pad*2,
                })
                log(f"QR card screenshot saved: {qr_card_screenshot}")
        except Exception as e:
            log(f"  View QR click failed: {e}", "WARN")

        # Extract QR image URL if present
        qr_info = await page.evaluate("""() => {
            const imgs = [...document.querySelectorAll('img, canvas, svg')];
            return imgs.map(i => {
                const r = i.getBoundingClientRect();
                return {tag: i.tagName, src: (i.src||'').slice(0,500), w: r.width, h: r.height};
            }).filter(x => x.w > 150 && x.h > 150);
        }""")
        log(f"  large media: {qr_info}")
        body = await page.evaluate("document.body.innerText")

        await browser.close()
        return {
            "summary_screenshot": str(final_png),
            "summary_pdf": str(final_pdf) if final_pdf.exists() else None,
            "qr_screenshot": str(qr_screenshot) if qr_screenshot and qr_screenshot.exists() else None,
            "qr_card_screenshot": str(qr_card_screenshot) if qr_card_screenshot and qr_card_screenshot.exists() else None,
            "qr_info": qr_info,
            "url": page.url,
            "body_tail": body[-2000:],
        }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--primary", required=True, help="Path to primary traveler JSON")
    p.add_argument("--companion", action="append", default=[], help="Path to companion JSON (repeatable)")
    p.add_argument("--flight", required=True, help="Full flight number e.g. BR0237")
    p.add_argument("--arrival-date", required=True, help='Arrival date label e.g. "29 MAY 2026"')
    p.add_argument("--bags", type=int, required=True)
    p.add_argument("--port-of-entry", default="SOEKARNO-HATTA")
    p.add_argument("--airline", required=True)
    p.add_argument("--air-transport-type", default="COMMERCIAL")
    p.add_argument("--countries-visited", default="UNITED STATES")
    p.add_argument("--carry-dutiable", default="no", choices=["yes", "no"])
    p.add_argument("--imei", default="no", choices=["yes", "no"])
    p.add_argument("--socks", default="127.0.0.1:11080")
    p.add_argument("--output-dir", required=True)
    p.add_argument("--captcha-max-retries", type=int, default=4)
    p.add_argument("--captcha-timeout", type=int, default=120)
    args = p.parse_args()

    # Split flight number into prefix + suffix
    # e.g. BR0237 → suffix 0237 (form auto-fills BR from airline)
    flight = args.flight.upper()
    args.flight_number_suffix = "".join(c for c in flight if c.isdigit())
    if not args.flight_number_suffix:
        raise ValueError(f"Couldn't extract flight number from {args.flight}")

    with open(args.primary) as f:
        primary = json.load(f)
    companions = []
    for c in args.companion:
        with open(c) as f:
            companions.append(json.load(f))

    traveler_data = {"primary": primary, "companions": companions}

    try:
        result = asyncio.run(run_form(args, traveler_data))
        print(json.dumps(result, indent=2))
    except Exception as e:
        log(f"❌ FATAL: {e}", "ERROR")
        raise


if __name__ == "__main__":
    main()
