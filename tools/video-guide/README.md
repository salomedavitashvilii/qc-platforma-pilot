# ვიდეოგზამკვლევის ხელახალი გენერაცია

ვიდეოები იწერება QC Platforma-ს ნამდვილ ინტერფეისში, მხოლოდ სინთეტიკურ დემო ბაზაზე. ყოველი გაშვება ახალ ბაზას აგებს `%TEMP%`-ში, ამიტომ სცენარი ხელით აღდგენას არ საჭიროებს.

## რა არის საჭირო

- Microsoft Edge და Python, რომელსაც `playwright` აქვს. Playwright-ის ბრაუზერის ჩამოტვირთვა საჭირო არ არის.
- `ffmpeg.exe` (H.264-ით), მაგალითად `imageio-ffmpeg` პაკეტიდან, ცალკე საქაღალდეში.

## გაშვება (PowerShell)

```powershell
# 1. დემო სერვერი, ცალკე ფანჯარაში (პორტი 8350)
powershell -ExecutionPolicy Bypass -File tools\video-guide\run-demo.ps1

# 2. ყველა ვიდეო, სუბტიტრები, manifest და სრული ვიდეო
cd tools\video-guide
<python-playwright> -B build.py --ffmpeg <ffmpeg.exe> --out ..\..\app\guides\video

# 3. მხოლოდ ერთი თემა: --only qc  (intro, qc, preqc, notes, help)
# 4. /help-ის ვერსია: 3x, სუბტიტრების გარეშე (ორიგინალი რჩება)
<python-playwright> -B speedup.py --ffmpeg <ffmpeg.exe>
# 5. /help-ის შემოწმება Edge-ში (პორტი 8350)
<python-playwright> -B check_help.py
```

`qc`, `preqc` და `notes` სცენარები დემო ბაზაში წერენ, ამიტომ მათ გასამეორებლად ჯერ სერვერი თავიდან გაუშვით.

## ფაილები

| ფაილი | რა |
|---|---|
| `scenarios.py` | სცენარი და ქართული ტექსტი: ყოველი `r.say()` ერთი სუბტიტრია |
| `recorder.py` | ბრაუზერის კადრების ჩაწერა, კურსორი, მონიშვნა, სათაურები |
| `build.py` | MP4, WebVTT, `manifest.json`, `narration.md`, სრული ვიდეო |
| `demo_seed.py`, `run-demo.ps1` | სინთეტიკური დემო |
| `check_help.py` | `/help` ოთხ ეკრანზე |

## რა განსხვავდება Production-ისგან

- შესვლის გვერდზე დემო მომხმარებლების სია ჩაწერისას დამალულია; სესია კადრს მიღმა იხსნება და Google-ის ეკრანი ვიდეოში არ არის.
- დემო სერვერზე Pre-QC ამზომველისთვის ჩართულია (`QCP_PREQC_FIELD_VISIBLE=1`, `QCP_PREQC_REQUIRE_SURVEYOR=1`). Production-ის პარამეტრებს ეს არ ეხება.
- სცენარის შეცვლისას ტექსტი უნდა ემთხვეოდეს `app/templates`-ისა და `app/services/guide.py`-ის ნამდვილ წარწერებს.
