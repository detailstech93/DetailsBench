# DetailsBench

[![tests](https://github.com/detailstech93/DetailsBench/actions/workflows/tests.yml/badge.svg)](https://github.com/detailstech93/DetailsBench/actions/workflows/tests.yml)

**[English](#english) | [العربية](#العربية)**

---

<a id="english"></a>

## English

DetailsBench is a desktop app (Python, PySide6, SQLite) that finds, installs, runs and records PC benchmarks:
processor, graphics card, games, storage, AI and web. Every result is stored with the PC's specs, so runs on
different computers can be compared, and each session ends with an HTML report.

> **Beta.** Tests marked "not verified yet" on the Tests screen have not been checked on a real run. See
> [Tried on](#tried-on) for the PCs it ran on. If something fails, press **Report a problem** in the app: it saves a
> zip (personal details removed) and opens a GitHub issue to send it.

### What it does

- **This PC**: every part (processor, memory, graphics, drives, screen, board) with live readings, the power
  plan and the last run, on one screen (Copy specs).
- **Tests**: every test this PC can run, grouped as CPU, GPU, Storage, AI, Web and Stress. Each row says whether
  it is installed, how it runs (automatic, assisted or manual), whether it was verified on a real run and how long
  it takes on this PC (from its own past runs).
- **Games**: a card per game with its settings and its last result on this PC.
- **One-click install**: a missing test gets an Install button. It downloads only from the official source
  (winget, the vendor's site or GitHub release with a pinned size and SHA-256, or your Linux distribution's
  package manager) and tells you what it will download first.
- **Run all tests**: installs what is missing (after one question), then runs everything in one session with
  warm-up runs, measured runs, a pause between runs, an emergency stop and resume after a crash.
- **Results you can trust**: a rest check before each run, warm-up runs left out, driver time (interrupts) and
  other programs watched during the run, and one plain verdict per result: Trusted, Use with care, Run again or
  No result.
- **Reports**: one HTML report per test, one per session, one for a games line and one per stress test, with a
  chart per run. Export and backup of the database.
- **Results**: this PC's runs (a click on a result shows each run's value in plain words), every device in the
  results library, compare two to four devices, and rank every device on one test.
- **Games**: frame capture with PresentMon (Windows) or MangoHud (Linux), forced graphics settings and built-in
  benchmarks (Borderlands 3, Cyberpunk 2077, Far Cry 6, Red Dead Redemption 2, Shadow of the Tomb Raider), measured whole, with the game's own number next to the app's.
- **Remote mode**: an on/off switch on the Tests screen. When it is on, a phone or another computer on the same
  local network opens the address the app shows, types its one-time code, sees every test, starts them, follows
  each test and run with its scores and the time left, stops them and reads the report right there. Off by
  default; no internet.
- **Reports folder**: asked once, the first time; every report is saved there.
- **Telemetry**: temperatures, clocks and power during a run where the hardware reports them.
- **Stress tests**: CPU, GPU, CPU + GPU, memory, drive and whole system, with stability, heat and clocks over time.
- **Same conditions**: the power plan, Windows Game Mode, GPU scheduling, memory integrity and the graphics driver's
  settings are recorded with each result; compare warns when two results were made under different conditions.
- **Advanced**: the results library settings, export and backup, the frame rate of any game (PresentMon) and
  updates.

### Tests

| Group | Tests |
|---|---|
| CPU | 7-Zip (command line and File Manager), Cinebench 2026 (multi and single core), Geekbench 6 and 7, y-cruncher (Pi 1B and 2.5B), Blender (CPU), V-Ray (CPU), PassMark CPU and memory, HandBrake (x264 and x265), PugetBench (Photoshop, Premiere Pro) |
| GPU | Blender (GPU), V-Ray (GPU and RTX), PassMark 2D and 3D, Geekbench 6 and 7 (OpenCL, Vulkan; 7 also CUDA), GravityMark (Vulkan, OpenGL, Direct3D 12), vkmark, glmark2 |
| Games | Built-in benchmarks of Borderlands 3, Cyberpunk 2077, Far Cry 6, Red Dead Redemption 2, Shadow of the Tomb Raider, measured whole with the game's own number next to the app's; other Steam games with frame capture |
| Storage | DiskSpd (Windows), fio |
| AI | MLPerf Client (Phi-4 mini, Llama 3.1 8B, Phi-4 reasoning, Qwen3 8B), llama-benchy with LM Studio (Qwen3.5 4B, Gemma 4 12B, Qwen3.8 27B, plus any model you add) |
| Web | Speedometer 3.1, JetStream 3.0 |
| Stress | CPU, GPU, CPU + GPU, memory (RAM), drive (write, read, check), whole system |

Some tests are Windows only; the Tests screen hides what this PC cannot run and says why
(**Show tests this PC cannot run**).

### Tried on

Real runs of the app, so far:

| PC | Processor | Graphics | Systems |
|---|---|---|---|
| Laptop | Intel Core Ultra 9 275HX | NVIDIA GeForce RTX 5090 Laptop | Windows 11 |
| GMKtec NucBox K10 | Intel Core i9-13900HK | Intel Iris Xe | Windows 11 |
| GEEKOM A5 | AMD Ryzen 7 7730U | AMD Radeon (built in) | Windows 11, Fedora 45 (KDE) |
| Star Labs StarLite (12.5", 2-in-1) | Intel Core 3 N350 | Intel graphics (built in) | Fedora 44 Workstation |
| Windows on ARM PC | Qualcomm Snapdragon 8cx Gen 3 | Adreno (built in) | Windows 11 on ARM |
| Radxa Dragon Q8B | Qualcomm SC8280XP | Adreno 690 | Ubuntu 26.04 on ARM (Armbian) |

Also WSL2 on Windows 11. Not tried yet: other Linux distributions and separate AMD graphics cards.

### Requirements

- Windows 10/11 (x64 or ARM64) or Linux (x64 or ARM64: Debian/Ubuntu, Fedora, Arch, openSUSE; the app has not
  been tested on every Linux distribution yet). On ARM64 fewer tests run: many benchmark programs have no ARM build (the Tests screen says
  which).
- Python 3.10 or newer (the Windows and Linux installers below install it when it is missing).

### Install and run

Windows, one file: download `DetailsBench-Setup.bat` from the latest release and double-click it. Or one command
in PowerShell:

```powershell
irm https://raw.githubusercontent.com/detailstech93/DetailsBench/master/install.ps1 | iex
```

It installs Git and Python when they are missing (with winget, from their official installers; it asks once
first), downloads the app into `%USERPROFILE%\DetailsBench`, installs its Python libraries in its own `.venv`, adds
DetailsBench to the Start menu and the desktop and starts it. Run it again to update.

By hand (PowerShell):

```powershell
git clone https://github.com/detailstech93/DetailsBench.git
cd DetailsBench
py -3.10 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe scripts\main.py
```

Or double-click `run.bat` after the setup.

Linux, one command (Debian/Ubuntu, Fedora, Arch, openSUSE; also WSL2 on Windows 11):

```bash
curl -fsSL https://raw.githubusercontent.com/detailstech93/DetailsBench/master/install.sh | bash
```

It installs the system packages the app needs (asks for your password once), downloads the app into
`~/detailsbench`, installs its Python libraries in its own `.venv`, adds it to the applications menu and
starts it. Run the same command again to update. From a copy of the project: `bash install.sh`.

Tests: `pip install -r requirements-dev.txt`, then `python -m pytest -q`.

### Safety

- Downloads only from official sources, always shown and confirmed first.
- Never changes system settings; a program that needs administrator rights asks through Windows (UAC) or pkexec.
- A failed run never becomes a score. Nothing is uploaded, except by Geekbench: its free version always uploads
  each result to the Geekbench Browser, and the app says so before it runs.
- Database changes are additive only: older databases keep working.

### More documentation

- [Full technical details](docs/DETAILS.md)
- [Linux test guide](docs/LINUX_TEST_GUIDE.md)
- [Professional benchmarks](docs/PRO_BENCHMARKS.md)
- [What happens when something fails](docs/FAILURE_CASES.md)
- [Packaged build](packaging/README.md)

### License

GNU General Public License v3.0 ([LICENSE](LICENSE)): use, change and share it freely; a changed version you share
must stay under the same license, with its source. The benchmark programs the app installs keep their own licenses.

---

<a id="العربية"></a>

<div dir="rtl">

## العربية

**DetailsBench** تطبيق سطح مكتب (Python و PySide6 و SQLite) بيلاقي اختبارات الأداء للكمبيوتر، بيثبّتها،
بيشغّلها وبيسجّل نتائجها: المعالج، كرت الشاشة، الألعاب، التخزين، الذكاء الاصطناعي والويب. كل نتيجة بتنحفظ مع
مواصفات الجهاز، لهيك فيك تقارن بين أجهزة مختلفة، وكل جلسة بتخلص بتقرير HTML.

> **نسخة تجريبية (Beta).** الاختبارات المكتوب جنبها "not verified yet" ما تم اختبارها لسا على تشغيل حقيقي. الأجهزة يلي
> اشتغل عليها التطبيق بقسم [جرّبناه على](#tried-on-ar). إذا شي فشل معك، اكبس
> **Report a problem** بالتطبيق: بيحفظ ملف zip (بدون معلوماتك الشخصية) وبيفتح issue على GitHub لتبعتو.

### شو بيعمل

- **هذا الجهاز**: كل القطع (المعالج والذاكرة وكرت الشاشة والأقراص والشاشة واللوحة الأم) مع قراءات مباشرة، وخطة
  الطاقة وآخر تشغيل، بشاشة وحدة (مع زر نسخ المواصفات).
- **الاختبارات**: كل اختبار بيقدر هالجهاز يشغّله، مقسّمة: معالج، كرت شاشة، تخزين، ذكاء اصطناعي، ويب واختبارات ضغط. كل
  سطر بيقلك إذا الاختبار مثبّت، كيف بيشتغل (تلقائي، بمساعدة أو يدوي)، إذا تم اختبارو على تشغيل حقيقي، وقديش بياخد وقت
  عهالجهاز (من تشغيلاته القديمة).
- **الألعاب**: كرت لكل لعبة فيه إعداداتها وآخر نتيجة إلها عهالجهاز.
- **تثبيت بكبسة وحدة**: الاختبار الناقص إلو زر Install. بينزّل بس من المصدر الرسمي (winget، موقع الشركة أو GitHub
  مع حجم و SHA-256 مثبّتين، أو مدير الحزم بلينكس) وبيقلك شو رح ينزّل قبل ما يبلّش.
- **تشغيل كل الاختبارات**: بيثبّت الناقص (بعد سؤال واحد) وبعدين بيشغّل الكل بجلسة وحدة، مع تشغيلات تحمية، تشغيلات قياس (اختبار)،
  استراحة بين التشغيلات، زر إيقاف طوارئ، ومتابعة بعد أي انهيار.
- **نتائج فيك تثق فيها**: فحص راحة الجهاز قبل كل تشغيل، تشغيلات التحمية ما بتنحسب، مراقبة وقت الدرايفر (المقاطعات)
  والبرامج التانية أثناء التشغيل، وكلمة وحدة واضحة لكل نتيجة: Trusted أو Use with care أو Run again أو No result.
- **التقارير**: تقرير HTML لكل اختبار، ولكل جلسة، ولسلسلة الألعاب، ولكل اختبار ضغط، مع رسم بياني لكل تشغيل. مع تصدير
  ونسخ احتياطي لقاعدة البيانات.
- **النتائج**: تشغيلات هالجهاز (كبسة على أي نتيجة بتوريك قيمة كل تشغيل بكلام بسيط)، كل الأجهزة بمكتبة النتائج،
  مقارنة من جهازين لأربعة، وترتيب كل الأجهزة على اختبار واحد.
- **الألعاب**: قياس الفريمات بـ PresentMon (ويندوز) أو MangoHud (لينكس)، فرض إعدادات الغرافيك، والبنشمارك
  المدمج بالألعاب (Borderlands 3, Cyberpunk 2077, Far Cry 6, Red Dead Redemption 2, Shadow of the Tomb Raider)، بينقاس كامل ورقم اللعبة نفسها جنب رقم التطبيق.
- **وضع التحكم عن بعد**: زر تشغيل/إطفاء بشاشة الاختبارات. لما يكون شغّال، الموبايل أو أي كمبيوتر تاني عنفس الشبكة
  المحلية بيفتح العنوان يلي بيعرضه التطبيق، بيكتب الكود المؤقت، وبيشوف كل الاختبارات، بيشغّلها، بيتابع كل اختبار وتشغيل مع النتائج والوقت الباقي، بيوقفها وبيقرأ التقرير عنده. مطفي بشكل افتراضي، وما بيستعمل إنترنت.
- **مجلد التقارير**: التطبيق بيسألك مرة وحدة أول مرة وين بدك تنحفظ التقارير، وكل التقارير بتنحفظ فيه.
- **الحساسات**: الحرارة والترددات والاستهلاك أثناء التشغيل إذا القطع بتعطيها.
- **اختبارات الضغط**: المعالج، كرت الشاشة، الاثنين سوا، الرام، القرص والجهاز كامل، مع الثبات والحرارة والترددات مع الوقت.
- **نفس الظروف**: خطة الطاقة، Game Mode، جدولة كرت الشاشة، Memory integrity وإعدادات درايفر كرت الشاشة بتنحفظ مع كل
  نتيجة، والمقارنة بتنبّهك إذا نتيجتين انعملوا بظروف مختلفة.
- **متقدم**: إعدادات مكتبة النتائج، التصدير والنسخ الاحتياطي، قياس الفريمات لأي لعبة (PresentMon) والتحديثات.

### الاختبارات

| القسم | الاختبارات |
|---|---|
| المعالج | 7-Zip (سطر الأوامر و File Manager)، Cinebench 2026 (كل الأنوية ونواة وحدة)، Geekbench 6 و 7، y-cruncher (Pi 1B و 2.5B)، Blender (CPU)، V-Ray (CPU)، PassMark CPU والذاكرة، HandBrake (x264 و x265)، PugetBench (Photoshop و Premiere Pro) |
| كرت الشاشة | Blender (GPU)، V-Ray (GPU و RTX)، PassMark 2D و 3D، Geekbench 6 و 7 (OpenCL و Vulkan، و CUDA بـ 7)، GravityMark (Vulkan و OpenGL و Direct3D 12)، vkmark، glmark2 |
| الألعاب | البنشمارك المدمج بـ Borderlands 3, Cyberpunk 2077, Far Cry 6, Red Dead Redemption 2, Shadow of the Tomb Raider، بينقاس كامل ورقم اللعبة نفسها جنب رقم التطبيق؛ وباقي ألعاب Steam مع قياس الفريمات |
| التخزين | DiskSpd (ويندوز)، fio |
| الذكاء الاصطناعي | MLPerf Client (Phi-4 mini، Llama 3.1 8B، Phi-4 reasoning، Qwen3 8B)، و llama-benchy مع LM Studio (Qwen3.5 4B، Gemma 4 12B، Qwen3.8 27B، وأي موديل بتضيفه انت) |
| الويب | Speedometer 3.1، JetStream 3.0 |
| اختبارات الضغط | المعالج، كرت الشاشة، الاثنين سوا، الرام، القرص (كتابة وقراءة وتحقق)، الجهاز كامل |

في اختبارات بتشتغل عالويندوز بس؛ شاشة الاختبارات بتخبّي يلي ما بيشتغل عهالجهاز وبتقلك ليش
(**Show tests this PC cannot run**).

<a id="tried-on-ar"></a>

### جرّبناه على

تشغيلات حقيقية للتطبيق لهلق:

| الجهاز | المعالج | كرت الشاشة | الأنظمة |
|---|---|---|---|
| لابتوب | Intel Core Ultra 9 275HX | NVIDIA GeForce RTX 5090 Laptop | ويندوز 11 |
| GMKtec NucBox K10 | Intel Core i9-13900HK | Intel Iris Xe | ويندوز 11 |
| GEEKOM A5 | AMD Ryzen 7 7730U | AMD Radeon (مدمج) | ويندوز 11، Fedora 45 (KDE) |
| Star Labs StarLite (12.5"، 2 في 1) | Intel Core 3 N350 | Intel (مدمج) | Fedora 44 Workstation |
| جهاز ويندوز على ARM | Qualcomm Snapdragon 8cx Gen 3 | Adreno (مدمج) | ويندوز 11 على ARM |
| Radxa Dragon Q8B | Qualcomm SC8280XP | Adreno 690 | Ubuntu 26.04 على ARM (Armbian) |

وكمان WSL2 على ويندوز 11. ما جرّبناه لسا: توزيعات لينكس تانية وكروت شاشة AMD المنفصلة.

### المتطلبات

- ويندوز 10/11 (x64 أو ARM64) أو لينكس (x64 أو ARM64: Debian/Ubuntu و Fedora و Arch و openSUSE؛ لم يتم اختبار الأداة
  على كل توزيعات لينكس بعد). عـ ARM64 في اختبارات أقل: كتير برامج اختبار ما إلها نسخة ARM (شاشة الاختبارات بتقلك أيّا).
- Python 3.10 أو أحدث (أدوات التثبيت تحت بتثبّته إذا مو موجود).

### التثبيت والتشغيل

عالويندوز ملف واحد: نزّل `DetailsBench-Setup.bat` من آخر إصدار وكبس عليه دبل كليك. بيثبّت Git و Python إذا مو
موجودين (عن طريق winget من مصادرهم الرسمية، وبيسألك مرة وحدة قبل)، بينزّل التطبيق عـ `%USERPROFILE%\DetailsBench`،
بيثبّت مكتباته بـ `.venv` تبعه، بيضيفه لقائمة ابدأ وسطح المكتب وبيفتحه. نفس الملف بيحدّثه بعدين.

أوامر التثبيت نفسها يلي بالقسم الإنكليزي فوق ([Install and run](#install-and-run)): بتنسخ المشروع، بتعمل بيئة
`.venv`، بتثبّت `requirements.txt`، وبتشغّل `scripts/main.py`. عالويندوز فيك بعدها تكبس دبل كليك على `run.bat`.

عاللينكس في أمر واحد بيعمل كل شي (Debian/Ubuntu و Fedora و Arch و openSUSE، وكمان WSL2 عويندوز 11): بيثبّت
مكتبات النظام (بيطلب الباسورد مرة وحدة)، بينزّل التطبيق عـ `~/detailsbench`، بيثبّت مكتباته بـ `.venv` تبعه،
بيضيفه لقائمة البرامج وبيفتحه. نفس الأمر بيحدّثه بعدين:

<div dir="ltr">

```bash
curl -fsSL https://raw.githubusercontent.com/detailstech93/DetailsBench/master/install.sh | bash
```

</div>

### الأمان

- التنزيل بس من المصادر الرسمية، وبينعرض عليك وبتوافق قبل أي تنزيل.
- ما بيغيّر إعدادات النظام أبداً؛ البرنامج يلي بدو صلاحيات مدير بيطلبها عن طريق ويندوز (UAC) أو pkexec.
- التشغيل الفاشل ما بينحسب نتيجة أبداً. وما في شي بينرفع عالإنترنت، إلا Geekbench: نسخته المجانية دايماً بترفع
  كل نتيجة عـ Geekbench Browser، والتطبيق بيقلك هالشي قبل ما يشغّله.
- تغييرات قاعدة البيانات بس إضافات: قواعد البيانات القديمة بتضل تشتغل.

### توثيق أكتر (بالإنكليزي)

- [كل التفاصيل التقنية](docs/DETAILS.md)
- [دليل التجربة عاللينكس](docs/LINUX_TEST_GUIDE.md)
- [البنشماركات الاحترافية](docs/PRO_BENCHMARKS.md)
- [شو بيصير لما شي يفشل](docs/FAILURE_CASES.md)
- [النسخة المجمّعة](packaging/README.md)

### الرخصة

GNU General Public License v3.0 ([LICENSE](LICENSE)): فيك تستعمله وتعدّل عليه وتشاركه بحرية؛ وأي نسخة معدّلة
بتشاركها لازم تضل بنفس الرخصة ومع الكود تبعها. برامج الاختبار يلي بيثبّتها التطبيق إلها رخصها الخاصة.

</div>
