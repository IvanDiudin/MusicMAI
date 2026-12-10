"""Optional actual-browser test. Requires Playwright Chromium and FFmpeg."""
from pathlib import Path
import os
import re
import subprocess
import sys
import tempfile
import threading
from unittest.mock import patch

from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import server

QUERY = "Мрачная холодная зимняя ночь, немного меланхолии, без слов"


def advancing(page):
    return page.locator("#player").evaluate("""audio => new Promise(resolve => {
        if (audio.currentTime > 0) return resolve(audio.currentTime);
        const tick = setInterval(() => {
            if (audio.currentTime > 0) { clearInterval(tick); resolve(audio.currentTime); }
        },80);
        setTimeout(() => { clearInterval(tick); resolve(0); },4500);
    })""")


def main():
    source = ROOT/"static"/"previews"/"signal-to-noise.mp3"
    with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"MUSICMAI_LIBRARY":str(Path(folder)/"library.json")}), server.make_server(0) as srv:
        files = [source]
        for ext in ("wav","flac"):
            sample = Path(folder)/f"Licensed test.{ext}"
            subprocess.run(["ffmpeg","-v","error","-i",str(source),str(sample)],check=True)
            files.append(sample)
        worker = threading.Thread(target=srv.serve_forever,daemon=True)
        worker.start()
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
                page = browser.new_page(viewport={"width":1280,"height":1170})
                errors = []
                page.on("pageerror",lambda e: errors.append(str(e)))
                page.goto(f"http://127.0.0.1:{srv.server_port}")
                page.locator("#audio").set_input_files([str(f) for f in files])
                expect(page.locator("#tracks li")).to_have_count(3,timeout=30000)
                expect(page.locator("#features")).to_contain_text("MusiCNN")
                page.reload()
                expect(page.locator("#tracks li")).to_have_count(3)
                page.locator("#tracks button").first.click()
                assert advancing(page) > 0, "Original local audio did not play"
                page.locator("#reference").select_option(index=1)
                page.locator("#query").fill(QUERY)
                page.locator("#go").click()
                expect(page.locator("#results li").first).to_be_visible(timeout=12000)
                expect(page.locator("#search-status")).to_contain_text("холодно")
                expect(page.locator("#results a",has_text="Источник").first).to_have_attribute("href",re.compile(r"^https://"))
                page.get_by_role("button",name="Фрагмент 25 с").first.click()
                assert advancing(page) > 0, page.locator("#player").evaluate("a=>({src:a.currentSrc,ready:a.readyState,error:a.error?.message,status:document.querySelector('#player-status').textContent})")
                from PIL import Image
                photo=Path(folder)/"photo.png"
                Image.new("RGB",(240,140),(8,17,50)).save(photo)
                video=Path(folder)/"scene.webm"
                subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","testsrc2=size=128x96:rate=15",
                                "-f","lavfi","-i","sine=frequency=250:sample_rate=16000","-t","5",
                                "-c:v","libvpx","-c:a","libopus",str(video)],check=True)
                for mode in ("photo","video","weather"):
                    page.locator(f'[data-mode="{mode}"]').click()
                page.locator("#photo").set_input_files(str(photo))
                expect(page.locator("#photo-status")).to_contain_text("Яркость")
                page.locator("#video").set_input_files(str(video))
                expect(page.locator("#video-status")).to_contain_text("6 кадров",timeout=20000)
                expect(page.locator("#video-status")).to_contain_text("Звук видео учтён",timeout=8000)
                page.route("**/api/context/weather",lambda route: route.fulfill(status=502,json={"error":"Сервис погоды недоступен. Укажите условия вручную."}))
                page.locator("#city").fill("Москва")
                page.locator("#weather-city").click()
                expect(page.locator("#weather-status")).to_contain_text("недоступен")
                page.locator("#weather-temperature").fill("-15")
                page.locator("#weather-precipitation").select_option("snow")
                page.locator("#weather-night").check()
                page.locator("#weather-manual").click()
                expect(page.locator("#weather-status")).to_contain_text("Ручные условия")
                page.locator("#go").click()
                expect(page.locator("#search-status")).to_contain_text("Фото, Видео, Погода, Текст")
                expect(page.locator("#results li").first).to_be_visible()
                page.locator("#sources button",has_text="Фото").click()
                expect(page.locator("#sources button",has_text="Фото")).to_have_count(0)
                fake=Path(folder)/"invalid.png"
                fake.write_bytes(b"this is not an image")
                page.locator("#photo").set_input_files(str(fake))
                expect(page.locator("#photo-status")).to_contain_text("Остальные источники доступны")
                page.locator("#go").click()
                expect(page.locator("#search-status")).to_contain_text("Видео, Погода, Текст")
                assert not errors, errors
                if os.getenv("MUSICMAI_SCREENSHOT"):
                    page.screenshot(path=os.environ["MUSICMAI_SCREENSHOT"], full_page=True)
                print("PASS Chromium: MP3/WAV/FLAC, IndexedDB after reload, sound + text, real source, both audio players, photo, six video frames, video audio, weather fallback and five-source fusion.")
        finally:
            srv.shutdown()
            worker.join()


if __name__ == "__main__":
    main()
