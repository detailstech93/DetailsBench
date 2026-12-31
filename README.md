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
- **One-click install**: a missing test gets an Install button. It downloads only from the official source
  (winget, the vendor's site or GitHub release with a pinned size and SHA-256, or your Linux distribution's
  package manager) and tells you what it will download first.
- **Run all tests**: installs what is missing (after one question), then runs everything in one session with
  warm-up runs, measured runs, a pause between runs, an emergency stop and resume after a crash.
- **Results you can trust**: a rest check before each run (with the power the PC uses at rest), warm-up runs left
  out, driver time (interrupts) and other programs watched during the run, and one plain verdict per result:
  Trusted, Use with care, Run again or No result.
- **Reports**: one HTML report per test, one per session, one for a games line and one per stress test, with a
  chart per run. Export and backup of the database.
- **Results**: this PC's runs (a click on a result shows each run's value in plain words), every device in the
  results library, compare two to four devices, and rank every device on one test.
- **Games**: a card per game with its settings and its last result on this PC. The built-in benchmarks of
  Borderlands 3, Cyberpunk 2077, Far Cry 6, Red Dead Redemption 2 and Shadow of the Tomb Raider are measured whole,
  with the game's own number next to the app's; frame capture with PresentMon (Windows) or MangoHud (Linux).
- **Remote mode**: an on/off switch on the Tests screen. When it is on, a phone or another computer on the same
  local network opens the address the app shows, types its one-time code, sees every test, starts them, follows
  each test and run with its scores and the time left, stops them and reads the report right there. Off by
  default; no internet.
- **Phone notifications**: a note when a test fails and when the run ends, through Home Assistant's app or ntfy. Off
  by default (Advanced).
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
| CPU | 7-Zip (command line and File Manager), Cinebench 2026 (multi and single core), Geekbench 6 and 7, y-cruncher (Pi 1B and 2.5B), Blender (CPU), V-Ray (CPU), PassMark 11 and 12 (CPU and memory), HandBrake (x264 and x265), PugetBench (Photoshop, Premiere Pro, After Effects, Lightroom Classic, DaVinci Resolve) |
| GPU | Blender (GPU), V-Ray (GPU and RTX), PassMark 11 and 12 (2D and 3D), Geekbench 6 and 7 (OpenCL, Vulkan; 7 also CUDA), GravityMark (Vulkan, OpenGL, Direct3D 12), vkmark, glmark2 |
| Games | Built-in benchmarks of Borderlands 3, Cyberpunk 2077, Far Cry 6, Red Dead Redemption 2, Shadow of the Tomb Raider, measured whole with the game's own number next to the app's; other Steam games with frame capture |
| Storage | DiskSpd (Windows), fio, PassMark 12 (disk) |
| AI | MLPerf Client (Phi-4 mini, Llama 3.1 8B, Phi-4 reasoning, Qwen3 8B), llama-benchy with LM Studio (Qwen3.5 4B, Gemma 4 12B, Qwen3.8 27B, plus any model you add), Geekbench AI (CPU, DirectML, Intel GPU and NPU), PassMark 12 (NPU) |
| Power | Idle power (the whole PC at rest, from a smart plug in Home Assistant or the battery's drain) |
| Web | Speedometer 3.1, JetStream 3.0 |
| Stress | CPU, GPU, CPU + GPU, memory (RAM), drive (write, read, check), whole system |

Some tests are Windows only; the Tests screen hides what this PC cannot run and says why
(**Show tests this PC cannot run**).

### Tried on

Real runs of the app, so far:

| PC | Processor | Graphics | Systems |
|---|---|---|---|
| Olares One | Intel Core Ultra 9 275HX | NVIDIA GeForce RTX 5090 Laptop | Windows 11 |
| GMKtec NucBox K10 | Intel Core i9-13900HK | Intel graphics (built in) | Windows 11 |
| GMKtec NucBox G2 Plus | Intel N150 | Intel graphics (built in) | Ubuntu 26.04 |
| GEEKOM A5 | AMD Ryzen 7 7730U | AMD Radeon (built in) | Windows 11, Fedora 45 (KDE) |
| Star Labs StarLite (12.5", 2-in-1) | Intel Core 3 N350 | Intel graphics (built in) | Fedora 44 and 45 Workstation |
| AMD BC-250 board | AMD BC-250 | AMD BC-250 (built in) | Bazzite 45 |
| Raspberry Pi 5 | Broadcom BCM2712 (ARM) | Broadcom VideoCore VII | Debian 13 |
| Radxa Dragon Q8B | Qualcomm Snapdragon 8cx Gen 3 (SC8280XP) | Adreno 690 | Windows 11 on ARM, Ubuntu 26.04 on ARM (Armbian) |

Also WSL2 on Windows 11. Not tried yet: Windows 10, Arch, openSUSE, and separate AMD or Intel graphics cards.

### Known limits

- The phone page uses plain HTTP: use it on your own network only, or through a VPN such as Tailscale.
- The free versions of some programs print no score (Geekbench 6 and Geekbench AI on some systems): the app opens
  the result page and you type the score. Such a result is marked "Typed by you".
- Idle power needs a smart plug connected to Home Assistant, or a laptop running on its battery.
- A few vendors publish only an MD5 for their download, not a SHA-256; the app checks that one.

### Requirements

- Windows 10/11 (x64 or ARM64) or Linux (x64 or ARM64: Debian/Ubuntu, Fedora, Arch, openSUSE; the app has not
  been tested on every Linux distribution yet). On ARM64 fewer tests run: many benchmark programs have no ARM
  build (the Tests screen says which).
- Python 3.11 or newer (the Windows and Linux installers below install it when it is missing).

### Install and run

Windows, one file: download `DetailsBench-Setup.bat` from the latest release and double-click it. Or one command
in PowerShell:

```powershell
irm https://raw.githubusercontent.com/detailstech93/DetailsBench/master/install.ps1 | iex
```

It installs Python when it is missing (with winget, from its official installer; it asks once first), downloads
the newest release and checks it against GitHub's checksum, puts the app into `%USERPROFILE%\DetailsBench`, installs its Python libraries in its own `.venv`, adds
DetailsBench to the Start menu and the desktop and starts it. Run it again to update.

By hand (PowerShell):

```powershell
git clone https://github.com/detailstech93/DetailsBench.git
cd DetailsBench
py -3.12 -m venv .venv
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

يُعدّ **DetailsBench** تطبيقًا لسطح المكتب (Python و PySide6 و SQLite) يبحث عن اختبارات أداء الحاسوب، ويثبّتها، ويشغّلها،
ويسجّل نتائجها: المعالج، وبطاقة الرسوميات، والألعاب، والتخزين، والذكاء الاصطناعي، والويب. تُحفظ كل نتيجة مع
مواصفات الجهاز، مما يتيح المقارنة بين أجهزة مختلفة، وتنتهي كل جلسة بتقرير HTML.

> **نسخة تجريبية (Beta).** الاختبارات الموسومة بعبارة "not verified yet" لم تُختبر بعد في تشغيل حقيقي. انظر قسم
> [تم اختباره على](#tried-on-ar) لمعرفة الأجهزة التي عمل عليها التطبيق. إذا فشل شيء، فاضغط **Report a problem** في
> التطبيق: يحفظ ملف zip (بعد حذف البيانات الشخصية) ويفتح بلاغًا (issue) على GitHub لإرساله.

### ماذا يفعل

- **هذا الجهاز (This PC)**: جميع القطع (المعالج، والذاكرة، وبطاقة الرسوميات، والأقراص، والشاشة، واللوحة الأم) مع
  قراءات حيّة، وخطة الطاقة، وآخر تشغيل، في شاشة واحدة (مع زر نسخ المواصفات).
- **الاختبارات (Tests)**: كل اختبار يستطيع هذا الجهاز تشغيله، مقسّمًا إلى: المعالج، وبطاقة الرسوميات، والتخزين،
  والذكاء الاصطناعي، والويب، واختبارات الإجهاد. يبيّن كل سطر ما إذا كان الاختبار مثبّتًا، وطريقة تشغيله (تلقائي، أو
  بمساعدة، أو يدوي)، وما إذا تم اختباره في تشغيل حقيقي، والمدة التي يستغرقها على هذا الجهاز (بحسب مرات تشغيله السابقة).
- **التثبيت بنقرة واحدة**: يظهر زر Install للاختبار غير المثبّت. لا يُنزَّل شيء إلا من المصدر الرسمي (winget، أو
  موقع الشركة المطوّرة، أو إصدار GitHub مع حجم وبصمة SHA-256 محدّدين، أو مدير الحزم في توزيعة لينكس)، ويُعرض عليك
  ما سيُنزَّل قبل البدء.
- **تشغيل جميع الاختبارات**: يثبّت الناقص (بعد سؤال واحد)، ثم يشغّل كل شيء في جلسة واحدة، مع جولات إحماء،
  وجولات قياس، واستراحة بين الجولات، وزر إيقاف طارئ، واستئناف بعد أي انهيار.
- **نتائج موثوقة**: فحص لهدوء الجهاز قبل كل تشغيل (مع الطاقة التي يستهلكها وهو في حالة الراحة)، واستبعاد جولات
  الإحماء، ومراقبة وقت التعريفات (المقاطعات) والبرامج الأخرى أثناء التشغيل، وحكم واضح واحد لكل نتيجة: Trusted، أو
  Use with care، أو Run again، أو No result.
- **التقارير**: تقرير HTML لكل اختبار، وآخر لكل جلسة، وآخر لسلسلة الألعاب، وآخر لكل اختبار إجهاد، مع رسم بياني
  لكل جولة. كما يتيح تصدير قاعدة البيانات ونسخها احتياطيًا.
- **النتائج (Results)**: نتائج هذا الجهاز (النقر على أي نتيجة يعرض قيمة كل جولة بعبارات بسيطة)، وجميع الأجهزة
  في مكتبة النتائج، ومقارنة جهازين إلى أربعة أجهزة، وترتيب جميع الأجهزة في اختبار واحد.
- **الألعاب (Games)**: بطاقة لكل لعبة فيها إعداداتها وآخر نتيجة لها على هذا الجهاز. يُقاس الاختبار المدمج في
  Borderlands 3 و Cyberpunk 2077 و Far Cry 6 و Red Dead Redemption 2 و Shadow of the Tomb Raider كاملًا، ويُعرض رقم
  اللعبة نفسها بجانب رقم التطبيق؛ مع التقاط الإطارات بأداة PresentMon (ويندوز) أو MangoHud (لينكس).
- **التحكم عن بُعد**: مفتاح تشغيل وإيقاف في شاشة الاختبارات. عند تشغيله، يفتح الهاتف أو أي حاسوب آخر على الشبكة
  المحلية نفسها العنوان الذي يعرضه التطبيق، ويكتب الرمز المؤقت، فيرى جميع الاختبارات ويشغّلها، ويتابع كل اختبار
  وكل جولة مع نتائجها والوقت المتبقي، ويوقفها ويقرأ التقرير مباشرة. هذا الوضع متوقف افتراضيًا، ولا يستخدم الإنترنت.
- **إشعارات الهاتف**: إشعار عند فشل اختبار وعند انتهاء التشغيل، عبر تطبيق Home Assistant أو ntfy. متوقفة
  افتراضيًا (Advanced).
- **مجلد التقارير**: يسألك التطبيق مرة واحدة في المرة الأولى عن مكان حفظ التقارير، ثم تُحفظ جميعها فيه.
- **المستشعرات**: درجات الحرارة، والترددات، والطاقة أثناء التشغيل، إذا كانت القطع توفّرها.
- **اختبارات الإجهاد**: المعالج، وبطاقة الرسوميات، والاثنان معًا، والذاكرة، والقرص، والجهاز كاملًا، مع الثبات
  والحرارة والترددات على مدار الوقت.
- **الظروف نفسها**: تُسجَّل مع كل نتيجة خطة الطاقة، و Game Mode في ويندوز، وجدولة بطاقة الرسوميات، و Memory
  integrity، وإعدادات تعريف بطاقة الرسوميات؛ وتنبّهك المقارنة إذا أُجريت نتيجتان في ظروف مختلفة.
- **متقدم (Advanced)**: إعدادات مكتبة النتائج، والتصدير والنسخ الاحتياطي، وقياس معدل الإطارات لأي لعبة (PresentMon)،
  والتحديثات.

### الاختبارات

| الفئة | الاختبارات |
|---|---|
| المعالج | 7-Zip (سطر الأوامر و File Manager)، و Cinebench 2026 (جميع الأنوية ونواة واحدة)، و Geekbench 6 و 7، و y-cruncher (Pi 1B و 2.5B)، و Blender (CPU)، و V-Ray (CPU)، و PassMark 11 و 12 (المعالج والذاكرة)، و HandBrake (x264 و x265)، و PugetBench (Photoshop و Premiere Pro و After Effects و Lightroom Classic و DaVinci Resolve) |
| بطاقة الرسوميات | Blender (GPU)، و V-Ray (GPU و RTX)، و PassMark 11 و 12 (2D و 3D)، و Geekbench 6 و 7 (OpenCL و Vulkan، و CUDA في الإصدار 7)، و GravityMark (Vulkan و OpenGL و Direct3D 12)، و vkmark، و glmark2 |
| الألعاب | الاختبار المدمج في Borderlands 3 و Cyberpunk 2077 و Far Cry 6 و Red Dead Redemption 2 و Shadow of the Tomb Raider، يُقاس كاملًا مع رقم اللعبة نفسها بجانب رقم التطبيق؛ وبقية ألعاب Steam مع التقاط الإطارات |
| التخزين | DiskSpd (ويندوز)، و fio، و PassMark 12 (القرص) |
| الذكاء الاصطناعي | MLPerf Client (Phi-4 mini، و Llama 3.1 8B، و Phi-4 reasoning، و Qwen3 8B)، و llama-benchy مع LM Studio (Qwen3.5 4B، و Gemma 4 12B، و Qwen3.8 27B، وأي نموذج تضيفه)، و Geekbench AI (المعالج، و DirectML، ورسوميات Intel ووحدة NPU منها)، و PassMark 12 (NPU) |
| الطاقة | استهلاك الخمول Idle power (الجهاز كاملًا دون حمل، من مقبس ذكي في Home Assistant أو من تفريغ البطارية) |
| الويب | Speedometer 3.1، و JetStream 3.0 |
| اختبارات الإجهاد | المعالج، وبطاقة الرسوميات، والاثنان معًا، والذاكرة (RAM)، والقرص (كتابة وقراءة وتحقق)، والجهاز كاملًا |

بعض الاختبارات تعمل على ويندوز فقط؛ تُخفي شاشة الاختبارات ما لا يستطيع هذا الجهاز تشغيله وتبيّن السبب
(**Show tests this PC cannot run**).

<a id="tried-on-ar"></a>

### تم اختباره على

أجهزة شُغِّل عليها التطبيق فعليًا حتى الآن:

| الجهاز | المعالج | بطاقة الرسوميات | الأنظمة |
|---|---|---|---|
| Olares One | Intel Core Ultra 9 275HX | NVIDIA GeForce RTX 5090 Laptop | ويندوز 11 |
| GMKtec NucBox K10 | Intel Core i9-13900HK | Intel (مدمجة) | ويندوز 11 |
| GMKtec NucBox G2 Plus | Intel N150 | Intel (مدمجة) | Ubuntu 26.04 |
| GEEKOM A5 | AMD Ryzen 7 7730U | AMD Radeon (مدمجة) | ويندوز 11، و Fedora 45 (KDE) |
| Star Labs StarLite (12.5 إنش، 2 في 1) | Intel Core 3 N350 | Intel (مدمجة) | Fedora 44 و 45 Workstation |
| لوحة AMD BC-250 | AMD BC-250 | AMD BC-250 (مدمجة) | Bazzite 45 |
| Raspberry Pi 5 | Broadcom BCM2712 (ARM) | Broadcom VideoCore VII | Debian 13 |
| Radxa Dragon Q8B | Qualcomm Snapdragon 8cx Gen 3 (SC8280XP) | Adreno 690 | ويندوز 11 على ARM، و Ubuntu 26.04 على ARM (Armbian) |

وكذلك WSL2 على ويندوز 11. لم يُختبر بعد على: ويندوز 10، و Arch، و openSUSE، وبطاقات رسوميات AMD أو Intel المنفصلة.

### حدود معروفة

- تستخدم صفحة الهاتف بروتوكول HTTP غير المشفّر: استخدمها على شبكتك الخاصة فقط، أو عبر شبكة VPN مثل Tailscale.
- لا تعرض النسخ المجانية من بعض البرامج أي نتيجة (Geekbench 6 و Geekbench AI على بعض الأنظمة): يفتح التطبيق صفحة
  النتيجة وتكتبها بنفسك، وتوسم هذه النتيجة بعبارة "Typed by you".
- يحتاج اختبار استهلاك الطاقة في وضع الخمول إلى مقبس ذكي متصل بـ Home Assistant، أو إلى حاسوب محمول يعمل على بطاريته.
- لا ينشر بعض المطوّرين لبرامجهم سوى MD5 بدلًا من SHA-256، وهو ما يتحقق منه التطبيق.

### المتطلبات

- ويندوز 10 أو 11 (x64 أو ARM64)، أو لينكس (x64 أو ARM64: Debian/Ubuntu و Fedora و Arch و openSUSE؛ لم يُختبر
  التطبيق على جميع توزيعات لينكس بعد). على ARM64 تعمل اختبارات أقل، لأن كثيرًا من برامج الاختبار لا تملك إصدارًا
  لمعمارية ARM (تبيّن شاشة الاختبارات أيّها).
- يتطلب Python 3.11 أو أحدث (تثبّته أدوات التثبيت أدناه إن لم يكن موجودًا).

### التثبيت والتشغيل

على ويندوز بملف واحد: نزّل `DetailsBench-Setup.bat` من آخر إصدار وانقر عليه نقرًا مزدوجًا. يثبّت Python إن لم
يكن موجودًا (عبر winget ومن مصدره الرسمي، ويسألك مرة واحدة قبل ذلك)، وينزّل آخر إصدار ويتحقق من سلامته، ويضعه في
`%USERPROFILE%\DetailsBench`، ويثبّت مكتباته في بيئة `.venv` الخاصة به، ويضيفه إلى قائمة ابدأ وسطح المكتب، ثم يشغّله.
والملف نفسه يحدّثه لاحقًا.

أوامر التثبيت اليدوي هي نفسها الموجودة في القسم الإنجليزي أعلاه ([Install and run](#install-and-run)): نسخ المشروع،
وإنشاء بيئة `.venv`، وتثبيت `requirements.txt`، وتشغيل `scripts/main.py`. وعلى ويندوز يمكنك بعدها النقر نقرًا
مزدوجًا على `run.bat`.

على لينكس يكفي أمر واحد (Debian/Ubuntu و Fedora و Arch و openSUSE، وكذلك WSL2 على ويندوز 11): يثبّت حزم النظام
اللازمة (ويطلب كلمة المرور مرة واحدة)، وينزّل التطبيق إلى `~/detailsbench`، ويثبّت مكتباته في بيئة `.venv` الخاصة
به، ويضيفه إلى قائمة التطبيقات، ثم يشغّله. والأمر نفسه يحدّثه لاحقًا:

<div dir="ltr">

```bash
curl -fsSL https://raw.githubusercontent.com/detailstech93/DetailsBench/master/install.sh | bash
```

</div>

### الأمان

- لا يُنزَّل شيء إلا من المصادر الرسمية، ويُعرض عليك دائمًا وتوافق عليه أولًا.
- لا يغيّر إعدادات النظام أبدًا؛ والبرنامج الذي يحتاج إلى صلاحيات المسؤول يطلبها عبر ويندوز (UAC) أو pkexec.
- التشغيل الفاشل لا يُحسب نتيجة أبدًا. ولا يُرفع شيء إلى الإنترنت، باستثناء Geekbench: نسخته المجانية ترفع كل
  نتيجة إلى Geekbench Browser دائمًا، ويخبرك التطبيق بذلك قبل تشغيله.
- تغييرات قاعدة البيانات إضافات فقط: تبقى قواعد البيانات القديمة صالحة للعمل.

### مزيد من التوثيق (بالإنجليزية)

- [التفاصيل التقنية كاملة](docs/DETAILS.md)
- [دليل الاختبار على لينكس](docs/LINUX_TEST_GUIDE.md)
- [الاختبارات الاحترافية](docs/PRO_BENCHMARKS.md)
- [ماذا يحدث عند فشل شيء](docs/FAILURE_CASES.md)
- [النسخة المجمّعة](packaging/README.md)

### الترخيص

يخضع التطبيق لترخيص GNU General Public License v3.0 ([LICENSE](LICENSE)): يمكنك استخدامه وتعديله ومشاركته بحرية؛ وأي نسخة معدّلة
تشاركها يجب أن تبقى تحت الترخيص نفسه ومع شيفرتها المصدرية. وبرامج الاختبار التي يثبّتها التطبيق لها تراخيصها
الخاصة.

</div>
