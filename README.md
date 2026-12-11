<div align="center">
  <img src="assets/alanripdpi.png" alt="Alan-RIP-Dpi" width="240" />
  <h1>Alan-RIP-Dpi (Windows Desktop) — v1.7.0</h1>
  <p><b>Adaptive Anti-DPI Engine, Carrier Memory, WarmSocketPool & Multi-Path Racing, XHTTP v26, Universal Multi-Port IP Scanner, Super DNS Lab & Xray Routing Client for Windows</b></p>
  <p>
    <a href="https://github.com/DrAlanK/Alan-RIP-Dpi-Windows/releases/latest">Download Latest Release (v1.8.0)</a>
    ·
    <a href="https://github.com/DrAlanK/Alan-RIP-Dpi-Android">Android Version (Alan-RIP-Dpi-Android)</a>
    ·
    <a href="https://t.me/LabALan">Telegram Channel (@LabALan)</a>
  </p>
</div>

---

## معرفی اجمالی و تجربه کاربری (غیرفنی)

**Alan-RIP-Dpi** یک کلاینت دسکتاپ متن‌باز، سبک و مهندسی‌شده برای ویندوز مبتنی بر هسته **Xray-core v26** است که پیچیدگی‌های فنی دور زدن فیلترینگ (DPI)، یادگیری هوشمند شبکه، شتاب‌دهی اتصال، اسکن چندپورتی دیتاسنترها، مقابله با مسمومیت DNS، تفکیک برنامه‌ها و بهینه‌سازی مصرف سخت‌افزار را در یک رابط کاربری **هیبریدی نئومورفیسم و Liquid Glass ذغالی-طلایی** گرد هم آورده است:

- **یادگیری خودکار شبکه (AlanCarrierMemory) و قفل قطعی متد (Strict Method Lock):** ذخیره نرخ موفقیت، میانگین متحرک پینگ (`EMA Latency`) و بهترین IP تمیز به تفکیک شبکه ویندوز (SSID وای‌فای یا آداپتور فعال) و اولویت‌بندی خودکار متدهای برنده؛ به همراه امکان قفل قطعی اتصال روی متد دلخواه بدون چرخش خودکار.
- **شتاب‌دهی اتصال (WarmSocketPool + Racing چندمسیره + EMA RTT):** نگهداری ۳ سوکت TCP از پیش متصل با جایگزینی رویدادمحور (بدون Polling بیکار)، مسابقه هم‌زمان بین چند مسیر پس از اتصال اول یا RST زودهنگام و تشخیص سریع مرگ مسیر بر اساس RTT واقعی (`950ms` تا `3000ms`) همراه با Cooldown دوازده‌ثانیه‌ای.
- **پشتیبانی کامل از XHTTP (Xray-core v26) و مسیریابی اختصاصی تلگرام (MTProto):** پارس و ساخت کامل `xhttpSettings` شامل `mode` (پیش‌فرض `auto`) و دیکد JSON پارامتر `extra` برای عملکرد پایدار پشت CDN، فعال‌سازی پیش‌فرض `sniffing.routeOnly = true` و هدایت مستقیم رنج دیتاسنترهای تلگرام (`149.154.160.0/20` و `91.108.x.x`) به پروکسی.
- **مرکز هوشمند مخزن ابری (۳-تبه) و پینگ ۱۰۰٪ واقعی صفحه خانه:** دسترسی یک‌کلیکی از نوار کنترل خانه به تب‌های **موقعیت‌ها (کشورها)**، **فیلتر پروتکل و ترنسپورت** (`XHTTP`, `WS`, `gRPC`, `Reality`, `TLS`, `TCP`, `VLESS/VMess/Trojan/SS`) و **تست سرعت واقعی مخزن روی ۴ لاین موازی**؛ همراه با دکمه پینگ E2E واقعی داخل کارت پینگ خانه و ریست قطعی پینگ به `---` هنگام قطع اتصال.
- **اسکنر جامع IP چندپلتفرمی و چندپورتی + دیتابیس تگ‌بندی‌شده `subnets.txt`:** ادغام‌شده در تب **رادار IP تمیز**؛ همگام‌سازی خودکار ۱۰ دیتاسنتر (`CLOUDFLARE`, `AKAMAI`, `FASTLY_RAILWAY`, `CLOUDFRONT`, `GCORE`, `ARVAN`, `EDGIO`, `BUNNY`, `GOOGLE_GCP`, `AZURE`) از گیت‌هاب، تشخیص خودکار دیتاسنتر و **POP** با CIDR و هدرهای پاسخ واقعی، ورودی متن/فایل `.txt`/`.csv` (تک IP، `IP:Port`، CIDR، رنج و دامنه با استخراج خودکار SNI)، اسکن چندپورتی با نمایش **Jitter (`±ms`)**، حالت **Gentle Mode (ضدبلاک ISP)** و تنظیم دستی `Worker / Timeout / Probes / Delay`.
- **کلون سریع IP تمیز با حفظ `host` و `sni`:** جایگزینی ایمن آدرس روی VLESS/VMess/Trojan/XHTTP/WS/gRPC بدون آسیب به هدرهای CDN و نوا.
- **مرکز تنظیمات Pro NetOps (۵ تب) و آزمایشگاه Super DNS:** سه معماری DNS (`Split-Horizon`، `Zero-Leak`، `FakeDNS Turbo`)، ربایش اجباری پورت ۵۳، `EDNS Client IP`، جدول `Hosts`، بنچمارک زنده DoH/UDP با تشخیص مسمومیت `10.10.34.x`، پاکسازی خودکار کش DNS (داخلی + ویندوز) و دکمه **ذخیره و اعمال فوری (Hot-Reload)**.
- **بهینه‌سازی عمیق سخت‌افزار، Watchdog غیرفعال و `MTU = 1280`:** مهار رم Xray (`GOMEMLIMIT` / `GOGC` / `Policy BufferSize`)، استخر بافر ۳۲ کیلوبایتی، توقف کامل انیمیشن‌های تزئینی در پس‌زمینه و تب‌های غیرفعال، Watchdog غیرفعال بر مبنای عبور ترافیک واقعی (`rxDelta >= 2KB`، ۶۰/۱۰ ثانیه)، بررسی غیرمسدودکننده آپدیت گیت‌هاب هنگام اجرا و **پشتیبان‌گیری/بازیابی کامل JSON** (فایل و کلیپ‌بورد).

> **نسخه اندروید:** برای استفاده روی موبایل، به ریپازیتوری رسمی اندروید در آدرس **[DrAlanK/Alan-RIP-Dpi-Android](https://github.com/DrAlanK/Alan-RIP-Dpi-Android)** مراجعه کنید.

---

## کانال تلگرام

برای دریافت آخرین نسخه‌ها، اطلاعیه‌ها، آموزش‌ها و کانفیگ‌ها، عضو کانال تلگرام شوید:

**[@LabALan](https://t.me/LabALan)** — https://t.me/LabALan

---

## معماری فنی و نحوه عملکرد موتور (Technical Architecture)

### ۱. زنجیره پردازش ترافیک در `Alan-RIP-Dpi v1.7.0`

```text
[ Windows Apps / Per-App Split Gateway (:10811) / AlanTUN (MTU 1280) ]
           │
           ▼  (SOCKS5 :10808 / HTTP :10809 / routeOnly=true / Port-53 Hijack)
   [ Xray-Core v26 Engine ]  ──(XHTTP + MTProto Routing + Super DNS Lab + Low-RAM Policy)
           │
           ▼  (Local Loopback 127.0.0.1:20809)
[ FullDuplexMutatorBridge ]  ──(WarmSocketPool + Multi-Path Racing + EMA RTT + VEC-00..28)
           │
           ▼  (Physical NIC Direct Socket / BufferPool 32KB / Loop-Free)
   [ Remote Edge / Server ]
```

### ۲. موتورهای کلیدی نسخه `v1.7.0`

- **حافظه شبکه و قفل متد (`carrier_memory.py`):** تفکیک خودکار بر اساس SSID وای‌فای یا گیت‌وی آداپتور فعال ویندوز، ذخیره نرخ موفقیت و `EMA Latency` در `configs/carrier_memory.json` و اعمال قفل قطعی متد (`Strict Method Lock`) در `build_vector_plan` و `Watchdog`.
- **استخر سوکت گرم و Racing (`warm_pool.py`):** نگهداری تا ۳ سوکت پیش‌متصل با Debounce دوثانیه‌ای بدون مصرف CPU در حالت بیکار + مسابقه هم‌زمان روی ۲ تا ۳ مسیر متمایز با مهلت تطبیقی `EMA RTT (950ms..3000ms)` و `Cooldown 12s`.
- **اسکنر جامع IP و دیتابیس دیتاسنتر (`subnet_scanner.py`):** پارسر تگ‌بندی‌شده `subnets.txt` (۱۰ دیتاسنتر + کش محلی)، تشخیص POP از هدرهای `cf-ray`، `x-amz-cf-pop`، `x-served-by`، `AkamaiGHost`، `ArvanCloud`، `BunnyCDN`، `Gcore`، `Edgio` و `Azure`، محاسبه Jitter و حالت Gentle Mode ضدبلاک ISP.
- **پشتیبان‌گیری اتمی کامل (`backup_manager.py`):** خروجی و ورودی یکپارچه فایل `.json` و کلیپ‌بورد شامل کل کانفیگ‌ها، ساب‌ها، تنظیمات NetOps/DNS/Routing، قفل متد، سرورهای DoH سفارشی و حافظه یادگیری شبکه.

### ۳. ساختار پروژه

```plaintext
Alan-RIP-Dpi/
├── main.py                      # نقطه ورود، مدیریت فونت‌ها و همگام‌ساز ترد اصلی Qt
├── build_release.ps1            # اسکریپت ساخت نسخه پرتابل ویندوز (PyInstaller)
├── core/                        # باینری‌های هسته (xray.exe v26, wintun.dll, geoip/geosite)
├── assets/                      # لوگوها (alanripdpi.png)، آیکون‌ها و فونت‌های باندل‌شده
└── alan_dpi/
    ├── engine/
    │   ├── models.py            # مدل‌های داده، تنظیمات v1.7.0 (MTU=1280) و ۲۹ بردار
    │   ├── carrier_memory.py    # یادگیری خودکار شبکه/اپراتور (EMA) و قفل قطعی متد
    │   ├── warm_pool.py         # WarmSocketPool (۳ سوکت) و AdaptiveRacingDialer (EMA RTT)
    │   ├── subnet_scanner.py    # پارسر subnets.txt، تشخیص دیتاسنتر/POP و اسکنر چندپورتی
    │   ├── backup_manager.py    # پشتیبان‌گیری و بازیابی کامل JSON (فایل و کلیپ‌بورد)
    │   ├── mutator.py           # پارسر بایتی ClientHello، برش چندپروازه 0x17 و Offload Bypass
    │   ├── bridge.py            # پراکسی Full-Duplex با استخر بافر 32KB، Racing و PMTU Guard
    │   ├── xray_driver.py       # کامپایلر Xray v26 (XHTTP + MTProto + Super DNS + Low-RAM)
    │   ├── clean_ip.py          # رادار CIDR کلودفلر با تستر MemoryBIO و فیلتر محافظ PaaS
    │   ├── verifier.py          # پینگ واقعی E2E، دانلود 160KB، آپلود 192KB و Gemini سه‌لایه
    │   ├── per_app_proxy.py     # گیت‌وی تفکیک برنامه‌ها (IPv4/IPv6 + مسیر صفر CPU در حالت خاموش)
    │   ├── doh_shield.py        # سپر و اسکنر DNS-over-HTTPS (DNSveil)
    │   ├── tun_manager.py       # مدیریت کارت مجازی Wintun (MTU 1280)، جدول Route و UAC
    │   ├── updater.py           # سرویس بررسی غیرمسدودکننده آخرین ریلیز GitHub
    │   ├── autopilot.py         # ماشین حالت هوشمند، Watchdog غیرفعال، DNS Bench و Repo SpeedTest
    │   └── qt_adapter.py        # پل Thread-Safe رابط گرافیکی با محافظ ضدبازگشت select_config
    └── ui/                      # رابط هیبریدی نئومورفیسم / Liquid Glass با کنترلر صفر-CPU پس‌زمینه
```

---

## منابع و پروژه‌های استفاده‌شده (Credits & Third-Party)

این پروژه بر پایه‌ی کارهای متن‌باز زیر ساخته شده است و از همه‌ی توسعه‌دهندگانشان سپاسگزاریم:

- [Xray-core](https://github.com/XTLS/Xray-core) — هسته‌ی اصلی مسیریابی و پروتکل‌ها (VLESS, VMess, Trojan, Shadowsocks, SOCKS5, Hysteria2, TUIC, XHTTP) تحت لایسنس MPL-2.0.
- [Wintun](https://www.wintun.net/) — درایور کارت شبکه‌ی مجازی لایه ۳ برای حالت TUN (درایور کارت شبکه‌ی مجازی لایه ۳).
- [Qt for Python (PySide6)](https://www.qt.io/qt-for-python) — چارچوب رابط گرافیکی.
- [PyInstaller](https://pyinstaller.org/) — ساخت نسخه‌ی Portable.
- [Vazirmatn](https://github.com/rastikerdar/vazirmatn) و [JetBrains Mono](https://github.com/JetBrains/JetBrainsMono) — فونت‌های باندل‌شده (لایسنس OFL).
- Geoip / Geosite — دیتابیس‌های مسیریابی جغرافیایی همراه هسته‌ی Xray.

هر کدام از این پروژه‌ها تحت لایسنس خودشان هستند و لایسنس Alan-RIP-Dpi روی آن‌ها اعمال نمی‌شود.

## قدردانی (Acknowledgments)

تشکر و قدردانی ویژه از [Floxu1](https://github.com/Floxu1/) بابت ابداع متد OOB (Out-of-Band) و کمک‌های فنی ارزشمند ایشان در روند طراحی و تکامل متدهای عبوری این پروژه.

## لایسنس (License)

این پروژه تحت لایسنس **GNU Affero General Public License v3.0 (AGPL-3.0)** به همراه بندهای مجاز **ماده ۷ (Section 7)** منتشر شده است. متن کامل لایسنس در فایل [LICENSE](LICENSE) و شرایط تکمیلی در فایل [NOTICE](NOTICE) قرار دارد.

- **الزام پابلیک بودن سورس:** طبق **AGPL-3.0**، سورس‌کد نسخه‌های تغییریافته و مشتق‌شده باید تحت همین لایسنس در دسترس عموم قرار گیرد.
- **کریدیت اجباری (بند 7b):** هر فورک، پورت یا پروژه‌ای که از کد یا متدهای Anti-DPI و **VEC** استفاده کند، موظف به حفظ کریدیت و لینک مستقیم به **DrAlanK** (`https://github.com/DrAlanK/Alan-RIP-Dpi-Windows`) در `README`، فایل `NOTICE`، هدر فایل‌های هسته و بخش **About / Credits** برنامه است.
- **اصالت متدهای VEC و ممنوعیت ریبرند (بندهای 7c و 7e):** فورک‌ها باید تغییریافته بودن نسخه را مشخص کنند، حق ندارند متدهای **VEC** و موتور Anti-DPI را به نام ابداع خودشان جا بزنند و مجاز به استفاده از نام و لوگوی **Alan-RIP-Dpi** نیستند؛ بلکه باید با اسم و لوگوی جدید خود منتشر شوند.
- **منابع ثالث:** هسته **Xray-core** تحت لایسنس **MPL-2.0** و سایر اجزای متن‌باز تحت لایسنس‌های مربوط به خود ارائه می‌شوند (جزئیات در فایل [NOTICE](NOTICE)).
