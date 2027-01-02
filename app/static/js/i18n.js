/* ==========================================================================
   Stupid Bot — Bilingual i18n Engine (Default: Thai 'th', supports 'en')
   ========================================================================== */

(function () {
    'use strict';

    const LANG_KEY = 'bitkub_lang';

    const DICT = {
        th: {
            // Brand & Navigation
            'brand.subtitle': 'เทรดอัตโนมัติอัจฉริยะ',
            'nav.workspace': 'เมนูหลัก',
            'nav.dashboard': 'แดชบอร์ด',
            'nav.strategies': 'บอท',
            'nav.bot': 'บอท',
            'nav.quick_trade': 'เทรดด่วน',
            'nav.trade': 'เทรด',
            'nav.settings': 'ตั้งค่า',
            'nav.pricing': 'ใช้งานฟรี',
            'nav.contact': 'ติดต่อ',
            'nav.admin': 'แอดมิน',
            'nav.logout': 'ออกจากระบบ',
            'nav.sign_in': 'เข้าสู่ระบบ',
            'nav.get_started': 'สมัครฟรี',
            'nav.api_status': 'เชื่อมต่อ Bitkub API v4',
            'nav.api_desc': 'เข้ารหัส API Key และคุมความเสี่ยงอัตโนมัติ',
            'nav.toggle_theme': 'สลับโหมดสว่าง/มืด',

            // Plan Badges
            'plan.trial': 'ทดลองฟรี',
            'plan.pro': 'PRO รายเดือน',
            'plan.lifetime': 'LIFETIME',
            'plan.free': 'สมาชิกฟรี',
            'plan.days_left': 'วัน',

            // Auth / Landing (Concise)
            'auth.eyebrow': 'ฟรีหลังแอดมินอนุมัติ · พอร์ตจำลอง ฿100,000',
            'auth.eyebrow_reg': 'สมัครฟรี รอแอดมินอนุมัติ · พอร์ตจำลอง ฿100,000',
            'auth.hero_title_1': 'บอทเทรด Bitkub ',
            'auth.hero_title_accent': 'ที่เรียบและมีวินัย',
            'auth.hero_sub': 'จัดการพอร์ต 24 ชม. ด้วย Groq AI, Smart DCA, Grid และ Rebalance พร้อมพอร์ตจำลองให้ทดสอบก่อนใช้เงินจริง',
            'auth.reg_title_1': 'เริ่มต้นใช้งาน ',
            'auth.reg_title_accent': 'หลังแอดมินอนุมัติ',
            'auth.reg_sub': 'เปิดบัญชีในไม่กี่วินาที ทดลองกลยุทธ์ด้วยราคาจริงจาก Bitkub แล้วค่อยเชื่อม API เมื่อพร้อม',
            'auth.card_ai_title': 'Groq AI Trader',
            'auth.card_ai_desc': 'AI วิเคราะห์ RSI/EMA/BB พร้อมให้เหตุผลภาษาไทยและระดับความมั่นใจ',
            'auth.card_sim_title': 'พอร์ตจำลอง ฿100,000',
            'auth.card_sim_desc': 'ฝึกเทรดจริงและรันบอทด้วยราคาสดจาก Bitkub โดยไม่เสี่ยงเงินจริง',
            'auth.card_low_title': 'กองทุนหลายเหรียญ & DCA',
            'auth.card_low_desc': 'จัดพอร์ต Rebalance หลายเหรียญอัตโนมัติ และ Smart DCA ช้อนซื้อตอนย่อ',
            'auth.card_med_title': 'สวิง & กริดเทรดดิ้ง',
            'auth.card_med_desc': 'บอท Grid เก็บกำไรไซด์เวย์, EMA 20/50 และ RSI พร้อม SL/TP',
            'auth.card_high_title': 'ระยะสั้น & โมเมนตัม',
            'auth.card_high_desc': 'Bollinger Breakout และ Momentum Scalping ป้องกันพอร์ตด้วย Trailing Stop',
            'auth.card_sec_title': 'ปลอดภัยระดับ Production',
            'auth.card_sec_desc': 'เข้ารหัส API Key ด้วย Fernet, ป้องกัน CSRF และ Rate Limit ทุกคำขอ',
            'auth.badge_ai': 'AI ใหม่',
            'auth.badge_sim': 'ฟรี ฿100K',
            'auth.badge_hardened': 'ปลอดภัยสูง',
            'auth.badge_encrypted': 'เข้ารหัสแล้ว',
            'auth.pricing_trial': 'ทดลองฟรี 2 เดือน',
            'auth.pricing_pro': 'Pro ฿500/ด.',
            'auth.pricing_life': 'ซื้อขาด ฿5,000',
            'auth.view_pricing': 'ดูแพ็กเกจทั้งหมด',
            'auth.contact_us': 'ติดต่อสอบถาม',
            'auth.login_title': 'ยินดีต้อนรับกลับ',
            'auth.login_sub': 'เข้าสู่ระบบเพื่อจัดการพอร์ตและบอทเทรดของคุณ',
            'auth.register_title': 'สร้างบัญชีใหม่',
            'auth.register_sub': 'สมัครฟรี รอแอดมินอนุมัติ แล้วใช้ได้ทุกฟีเจอร์',
            'auth.username': 'ชื่อผู้ใช้ หรือ อีเมล',
            'auth.choose_username': 'ตั้งชื่อผู้ใช้',
            'auth.username_ph': 'กรอกชื่อผู้ใช้หรืออีเมลของคุณ',
            'auth.choose_username_ph': 'เช่น trader_pro',
            'auth.password': 'รหัสผ่าน',
            'auth.set_password': 'ตั้งรหัสผ่าน',
            'auth.password_ph': 'กรอกรหัสผ่านของคุณ',
            'auth.set_password_ph': 'อย่างน้อย 8 ตัวอักษร',
            'auth.password_hint': 'ใช้รหัสผ่านอย่างน้อย 8 ตัวอักษรเพื่อความปลอดภัยสูงสุด',
            'auth.btn_login': 'เข้าสู่ระบบ',
            'auth.btn_register': 'สร้างบัญชี',
            'auth.no_account': 'ยังไม่มีบัญชีใช่ไหม?',
            'auth.create_account': 'สมัครสมาชิกฟรี',
            'auth.has_account': 'มีบัญชีอยู่แล้ว?',

            // Risk Badges
            'risk.low': 'เสี่ยงต่ำ',
            'risk.medium': 'เสี่ยงกลาง',
            'risk.high': 'เสี่ยงสูง',
            'risk.all': 'ทั้งหมด',
            'horizon.long': 'ระยะยาว',
            'horizon.short': 'ระยะสั้น',

            // Error Page
            'error.title': 'เกิดข้อผิดพลาด',
            'error.back_dashboard': 'กลับไปที่แดชบอร์ด',
            'error.back_login': 'กลับไปหน้าเข้าสู่ระบบ',

            // Dashboard
            'dash.title': 'แดชบอร์ดพอร์ตโฟลิโอ',
            'dash.total_balance': 'มูลค่าพอร์ตรวม (THB)',
            'dash.live_connected': 'เชื่อมแล้ว',
            'dash.api_offline': 'ออฟไลน์',
            'dash.active_bots': 'บอทที่ทำงานอยู่',
            'dash.paper_bots': 'โหมดจำลอง',
            'dash.thb_available': 'เงินบาทพร้อมใช้',
            'dash.assets_held': 'เหรียญที่ถือ',
            'dash.allocation_title': 'สัดส่วนสินทรัพย์ในพอร์ต',
            'dash.allocation_sub': 'แสดงสัดส่วนเหรียญเทียบมูลค่ารวม',
            'dash.perf_title': 'แนวโน้มมูลค่าพอร์ต',
            'dash.perf_sub': 'บันทึกมูลค่าพอร์ตย้อนหลัง (THB)',
            'dash.quick_trade': 'ซื้อ/ขายด่วน (Manual Trade)',
            'dash.buy': 'ซื้อ (Buy)',
            'dash.sell': 'ขาย (Sell)',
            'dash.select_coin': 'เลือกเหรียญ',
            'dash.amount_thb': 'จำนวนเงิน (THB)',
            'dash.amount_coin': 'จำนวนเหรียญ',
            'dash.submit_buy': 'ส่งคำสั่งซื้อทันที',
            'dash.submit_sell': 'ส่งคำสั่งขายทันที',
            'dash.min_order_note': 'ขั้นต่ำ Bitkub 10 THB ต่อคำสั่ง',
            'dash.holdings': 'สินทรัพย์ที่ถือครอง',
            'dash.recent_activity': 'ประวัติธุรกรรมล่าสุด',
            'dash.tab_trades': 'ประวัติเทรด',
            'dash.tab_txns': 'ฝาก / ถอน',
            'dash.no_trades': 'ยังไม่มีประวัติการเทรด',
            'dash.no_txns': 'ยังไม่มีประวัติการฝาก/ถอน',
            'dash.no_assets': 'ยังไม่มีสินทรัพย์ในพอร์ต',

            // Bot Control & Strategies
            'bot.title': 'จัดการบอท',
            'bot.subtitle': 'เปิด ปิด แก้ไข และสร้างบอทได้จากหน้านี้',
            'bot.presets_title': 'กลยุทธ์แนะนำ (กดใช้ได้ทันที)',
            'bot.presets_sub': 'ค่าพารามิเตอร์ที่ปรับแต่งมาอย่างเหมาะสม พร้อมคู่มือภาพเคลื่อนไหว',
            'bot.apply_preset': 'ใช้ค่าแนะนำ',
            'bot.animated_guide': 'คู่มือ Animation',
            'bot.guide_short': 'วิธีทำงาน',
            'bot.create_title': 'สร้าง / ตั้งค่าบอทใหม่',
            'bot.edit_title': 'แก้ไขกลยุทธ์บอท',
            'bot.active_title': 'รายการบอทของคุณ',
            'bot.history_title': 'ประวัติการทำงานของบอท',
            'bot.strategy_type': 'ประเภทกลยุทธ์',
            'bot.coin_pair': 'คู่เหรียญ',
            'bot.risk_mgmt': 'การจัดการความเสี่ยง & โหมดจำลอง',
            'bot.paper_mode': 'โหมดจำลอง',
            'bot.paper_desc': 'จำลองการซื้อขายด้วยราคาจริงโดยไม่ส่งคำสั่งจริงไป Bitkub',
            'bot.save_bot': 'บันทึกกลยุทธ์',
            'bot.rebalance_single': 'เหรียญเดียว (Single Coin)',
            'bot.rebalance_fund': 'กองทุนหลายเหรียญ (Multi-Coin Fund)',
            'bot.add_coin': 'เพิ่มเหรียญเข้ากองทุน',
            'bot.total_alloc': 'สัดส่วนรวม',
            'bot.must_equal_100': 'ต้องรวมกันเท่ากับ 100%',
            'bot.fund_presets': 'สูตรกองทุนแนะนำ',
            'bot.no_bots': 'ยังไม่มีบอทที่ตั้งค่าไว้ เลือกจากกลยุทธ์แนะนำด้านบนได้เลย',
            'bot.status_running': 'กำลังทำงาน',
            'bot.status_paused': 'หยุดชั่วคราว',
            'bot.mode_paper': 'จำลอง (Paper)',
            'bot.mode_live': 'เทรดจริง (Live)',

            // Settings
            'settings.title': 'ตั้งค่าระบบ',
            'settings.subtitle': 'จัดการการเชื่อมต่อ Bitkub API ความปลอดภัย ภาษา และธีม',
            'settings.api_section': 'การเชื่อมต่อ Bitkub API',
            'settings.api_key': 'Bitkub API Key',
            'settings.api_secret': 'Bitkub API Secret',
            'settings.test_conn': 'ทดสอบการเชื่อมต่อ',
            'settings.save_keys': 'บันทึก API Keys',
            'settings.security_section': 'ความปลอดภัย & การเข้ารหัส',
            'settings.appearance_section': 'รูปลักษณ์ & ภาษา',
            'settings.theme_mode': 'โหมดสี (Theme)',
            'settings.theme_desc': 'สลับระหว่างโหมดสว่างและโหมดมืดสไตล์ iOS',
            'settings.light': 'สว่าง',
            'settings.dark': 'มืด',
            'settings.language': 'ภาษา (Language)',
            'settings.language_desc': 'เลือกภาษาที่แสดงผลในแอป',

            // Coin Picker
            'picker.search_ph': 'ค้นหาเหรียญ เช่น BTC, ETH, SOL...',
            'picker.no_results': 'ไม่พบเหรียญที่ค้นหา',
            'picker.select_coin': 'เลือกเหรียญ...',
            'picker.live_price': 'ราคาล่าสุด',

            // Strategy Guide Modal
            'guide.modal_title': 'คู่มือการทำงานกลยุทธ์ (Interactive Guide)',
            'guide.how_it_works': 'หลักการทำงาน',
            'guide.best_for': 'เหมาะกับใคร',
            'guide.pros': 'จุดเด่น',
            'guide.risks': 'ข้อควรระวัง / ความเสี่ยง',
            'guide.apply_btn': 'ใช้การตั้งค่าแนะนำของกลยุทธ์นี้',
            'guide.close': 'ปิดหน้าต่าง',

            // Groq AI
            'ai.title': 'วิเคราะห์ตลาดด้วย Groq AI',
            'ai.subtitle': 'เลือกเหรียญเพื่อให้ AI วิเคราะห์สัญญาณสดพร้อมเหตุผลและ SL/TP',
            'ai.analyze_btn': 'วิเคราะห์ด้วย AI ทันที',
            'ai.analyzing': 'กำลังวิเคราะห์...',
            'ai.confidence': 'ความมั่นใจ AI',
            'ai.min_confidence': 'ความมั่นใจขั้นต่ำ (%)',
            'ai.model': 'โมเดล AI',
            'ai.last_reason': 'เหตุผลล่าสุดจาก AI',
            'ai.action': 'คำแนะนำ',

            // Per-Bot PnL
            'pnl.title': 'สรุปกำไร/ขาดทุนรายบอท',
            'pnl.subtitle': 'ติดตามผลงานของทุกบอทแบบเรียลไทม์',
            'pnl.total_pnl': 'กำไร/ขาดทุนรวม',
            'pnl.win_rate': 'Win Rate',
            'pnl.trades': 'รายการเทรด',
            'pnl.invested': 'เงินลงทุน',
            'pnl.best_bot': 'บอททำกำไรสูงสุด',
            'pnl.no_data': 'ยังไม่มีข้อมูลกำไร/ขาดทุนของบอท',

            // Simulation Wallet
            'sim.title': 'พอร์ตจำลอง (Simulation)',
            'sim.live_tab': 'พอร์ตจริง (Bitkub)',
            'sim.sim_tab': 'พอร์ตจำลอง (฿100k)',
            'sim.balance': 'เงินจำลองคงเหลือ',
            'sim.total_value': 'มูลค่าพอร์ตจำลองรวม',
            'sim.reset_btn': 'รีเซ็ต ฿100,000',
            'sim.mode_badge': 'โหมดฝึกซ้อม',

            // Market Opportunity Radar
            'radar.title': 'เรดาร์โอกาสทำกำไร (Live)',
            'radar.gainers': 'เหรียญกำลังพุ่ง',
            'radar.dips': 'เหรียญย่อตัวน่าจับตา',

            // Pricing & Auto-Payment
            'pricing.title': 'ใช้งานฟรี',
            'pricing.subtitle': 'สมัครครั้งเดียว ใช้ได้ทุกฟีเจอร์ ไม่มีแพ็กเกจรายเดือนและไม่มีระบบเครดิต',
            'pricing.trial_name': 'ทดลองใช้ฟรี 2 เดือน',
            'pricing.trial_price': '฿0',
            'pricing.trial_period': '60 วันสำหรับผู้ใช้ใหม่ทุกคน',
            'pricing.pro_name': 'Pro รายเดือน',
            'pricing.pro_price': '฿500',
            'pricing.pro_period': '/ เดือน',
            'pricing.life_name': 'ซื้อขาดตลอดชีพ (Lifetime)',
            'pricing.life_price': '฿5,000',
            'pricing.life_period': 'จ่ายครั้งเดียว ใช้ได้ตลอดชีพ',
            'pricing.popular': 'คุ้มที่สุด',
            'pricing.select_btn': 'เลือกแพ็กเกจนี้',
            'pricing.current_plan': 'แพ็กเกจปัจจุบันของคุณ',
            'pricing.checkout_title': 'ใช้งานฟรีสำหรับสมาชิก',
            'pricing.scan_qr': 'สมัครครั้งเดียว ใช้ได้ทุกฟีเจอร์',
            'pricing.sandbox_pay': 'ไม่มีการชำระเงิน',

            // Contact
            'contact.title': 'ติดต่อเรา',
            'contact.subtitle': 'สอบถามการใช้งาน แจ้งปัญหา หรือขอคำแนะนำการตั้งค่าบอท',
            'contact.name': 'ชื่อของคุณ',
            'contact.email': 'อีเมลติดต่อกลับ',
            'contact.subject': 'หัวข้อ',
            'contact.message': 'รายละเอียดข้อความ',
            'contact.send_btn': 'ส่งข้อความ',
            'contact.channels': 'ช่องทางติดต่อด่วน',

            // Admin
            'admin.title': 'แผงควบคุมผู้ดูแลระบบ (Admin)',
            'admin.users': 'จัดการผู้ใช้',
            'admin.payments': 'รายการชำระเงิน',
            'admin.inbox': 'กล่องข้อความติดต่อ',
            'admin.settings': 'ตั้งค่าแพลตฟอร์ม & API',

            // Sidebar Groups, Mobile Tabs & More Sheet
            'nav.group_overview': 'ภาพรวม',
            'nav.group_trading': 'การเทรด',
            'nav.group_account': 'บัญชี',
            'nav.home': 'หน้าหลัก',
            'nav.community': 'ชุมชนเทรด',
            'nav.community_short': 'ชุมชน',
            'nav.simulation': 'พอร์ตจำลอง',
            'nav.octobot': 'OctoBot Hub',
            'nav.wallets': 'กระเป๋าเงิน',
            'nav.wallets_short': 'กระเป๋า',
            'nav.my_profile': 'โปรไฟล์ของฉัน',
            'nav.profile': 'โปรไฟล์',
            'nav.more': 'เมนู',
            'nav.more_title': 'เมนูทั้งหมด',
            'nav.octobot_line': 'OctoBot & LINE OA',

            // Wallets
            'wallets.title': 'กระเป๋าเงิน',
            'wallets.subtitle': 'แยกเงินตามกลยุทธ์ กันบอทใช้เกินงบ',
            'wallets.create_btn': 'สร้างกระเป๋าใหม่',
            'wallets.transfer_btn': 'โอนเงินระหว่างกระเป๋า',
            'wallets.total_allocated': 'ยอดจัดสรรรวม',

            // Simulation Studio
            'sim.studio_title': 'พอร์ตจำลอง',
            'sim.studio_sub': 'ฝึกเทรดและรันบอทด้วยเงินจำลอง ฿100,000 ราคาจริงจาก Bitkub',
            'sim.quick_trade': 'เทรดจำลองด่วน',
            'sim.holdings': 'เหรียญที่ถือครอง',
            'sim.history': 'ประวัติการเทรดจำลอง',
            'sim.reset_confirm': 'รีเซ็ตพอร์ตจำลองกลับเป็น ฿100,000 ใช่หรือไม่?',

            // OctoBot & LINE OA
            'octobot.title': 'OctoBot Hub & LINE OA',
            'octobot.subtitle': 'ตัวชี้วัดตลาด, TradingView Webhook และ LINE OA Chatbot',
            'octobot.evaluator': 'ตัวชี้วัดสัญญาณ (Evaluator Matrix)',
            'octobot.webhooks': 'TradingView Webhooks',
            'octobot.line_title': 'LINE OA Chatbot & วิเคราะห์เหรียญเด่นตอนเช้า (LLM)',
            'octobot.line_save': 'บันทึกการตั้งค่า LINE',
            'octobot.line_test': 'ทดสอบส่ง Flex Menu เข้า LINE',
            'octobot.line_morning': 'ส่งวิเคราะห์เหรียญเด่นเช้านี้ (LLM)',
            'octobot.line_rich_menu': 'ติดตั้ง LINE Rich Menu 6 ปุ่ม',
            'octobot.line_configured': 'ตั้งค่าแล้ว',
            'octobot.line_pending': 'รอตั้งค่า',

            // Community & Profile
            'community.title': 'ชุมชนเทรด',
            'community.subtitle': 'แชร์ไอเดียเทรด กลยุทธ์ และมุมมองตลาดร่วมกับสมาชิก',
            'community.composer_ph': 'แชร์ไอเดียเทรด กลยุทธ์ หรือมุมมองตลาด...',
            'community.post_btn': 'โพสต์',
            'community.filter_all': 'ทั้งหมด',
            'community.filter_following': 'กำลังติดตาม',
            'community.filter_bullish': 'ขาขึ้น',
            'community.filter_top': 'ยอดนิยม',
            'community.top_traders': 'นักเทรดแอคทีฟ',
            'community.trending_coins': 'เหรียญที่ถูกพูดถึง',
            'profile.edit_btn': 'แก้ไขโปรไฟล์',
            'profile.follow': 'ติดตาม',
            'profile.following': 'กำลังติดตาม',
            'profile.followers': 'ผู้ติดตาม',
            'profile.posts': 'โพสต์',
            'profile.active_bots': 'บอทที่เปิด',
            'profile.save_btn': 'บันทึกโปรไฟล์',

            // Onboarding Checklist
            'onboarding.title': 'เริ่มต้นใช้งานใน 3 ขั้นตอน',
            'onboarding.subtitle': 'ตั้งค่าครบพร้อมเทรดอัตโนมัติในไม่กี่นาที',
            'onboarding.step1': 'ทดลองพอร์ตจำลอง ฿100,000',
            'onboarding.step2': 'เชื่อม Bitkub API หรือ LINE OA',
            'onboarding.step3': 'แนะนำตัวในชุมชนเทรด',
            'onboarding.dismiss': 'ซ่อนไว้ก่อน',

            // Referral, Circuit Breaker, Auth & Pricing Extras
            'settings.circuit_title': 'Global Circuit Breaker (จำกัดขาดทุนรายวัน)',
            'settings.circuit_desc': 'หยุดคำสั่งซื้ออัตโนมัติเมื่อขาดทุนรวมรายวันเกินเปอร์เซ็นต์ที่กำหนด',
            'settings.referral_title': 'ชวนเพื่อนมาใช้ด้วยกัน',
            'settings.referral_desc': 'แชร์ลิงก์ให้เพื่อนสมัคร หลังแอดมินอนุมัติแล้วใช้ได้ฟรีทั้งเว็บ',
            'settings.copy_link': 'คัดลอกลิงก์',
            'auth.forgot_password': 'ลืมรหัสผ่าน?',
            'auth.forgot_title': 'รีเซ็ตรหัสผ่าน',
            'auth.reset_title': 'ตั้งรหัสผ่านใหม่',
            'auth.referral_code': 'รหัสแนะนำเพื่อน (ไม่บังคับ)',
            'auth.referral_ph': 'เช่น KB1A2B3C',
            'auth.preview_disclaimer': 'ตัวอย่างพอร์ตจำลอง',
            'pricing.compare_title': 'เปรียบเทียบฟีเจอร์แต่ละแพ็กเกจ',
            'pricing.faq_title': 'คำถามที่พบบ่อย (FAQ)',
            'pricing.receipt_btn': 'พิมพ์ใบเสร็จ',

            // Common Confirm / Actions
            'common.confirm': 'ยืนยัน',
            'common.cancel': 'ยกเลิก',
            'common.ok': 'ตกลง',
            'common.delete': 'ลบรายการ',

            // Missing Keys Alignment (admin, contact, dashboard, pricing, notifications, line)
            'admin.subtitle': 'จัดการสมาชิก กล่องข้อความ และการตั้งค่าระบบ',
            'admin.total_users': 'สมาชิกทั้งหมด',
            'admin.active_plans': 'สมาชิกใช้งานอยู่',
            'admin.active_bots': 'บอทที่กำลังรัน',
            'admin.revenue': 'รายได้รวม',
            'admin.pending_pay': 'รอตรวจสลิป',
            'admin.unread_msg': 'ข้อความใหม่',
            'contact.channels_title': 'ช่องทางติดต่อด่วน',
            'contact.form_title': 'ส่งข้อความถึงทีมงาน',
            'contact.response_time': 'ตอบกลับภายใน 24 ชั่วโมง',
            'contact.submit': 'ส่งข้อความ',
            'onboard.badge': 'เริ่มต้นด่วน',
            'pnl.section_title': 'กำไร/ขาดทุนรายบอท (Per-Bot PnL)',
            'pnl.section_sub': 'ติดตามผลตอบแทน Win Rate และจำนวนเทรดของบอททุกตัว',
            'sim.reset': 'รีเซ็ต ฿100,000',
            'sim.tab': 'จำลอง ฿100k',
            'pricing.badge': 'แพ็กเกจสมาชิก',
            'pricing.trial_badge': 'ฟรี 60 วัน',
            'pricing.trial_title': 'ทดลองใช้ฟรี 2 เดือน',
            'pricing.pro_badge': 'ยอดนิยม',
            'pricing.pro_title': 'Pro รายเดือน',
            'pricing.choose_pro': 'เลือก Pro รายเดือน',
            'pricing.life_badge': 'คุ้มที่สุด',
            'pricing.life_title': 'ซื้อขาดตลอดชีพ (Lifetime)',
            'pricing.choose_life': 'เลือกซื้อขาดตลอดชีพ',
            'notif.title': 'การแจ้งเตือน',
            'notif.loading': 'กำลังโหลด...',
            'notif.empty': 'ยังไม่มีการแจ้งเตือน',
            'settings.clear_keys': 'ลบ / ตัดการเชื่อมต่อ API Key',
            'nav.smart_trade': 'SmartTrade',
            'smart.title': 'SmartTrade Terminal',
            'smart.subtitle': 'ตั้งจุดเข้า Split TP 3 ขั้น, Trailing Take Profit และ Stop-Loss อัตโนมัติแบบ 3Commas',
            'smart.open_btn': 'เปิด SmartTrade',
            'smart.ai_suggest': 'Groq AI แนะนำจุดเข้า + TP/SL',
            'smart.active_title': 'กำลังทำงาน',
            'smart.history_title': 'ประวัติ',
            'smart.breakeven': 'เลื่อน SL ไปจุดคุ้มทุนหลังชน TP1',
            'smart.close_market': 'ปิดออเดอร์ (Market)'
        },

        en: {
            // Brand & Navigation
            'brand.subtitle': 'Smart Trading',
            'nav.workspace': 'Workspace',
            'nav.dashboard': 'Dashboard',
            'nav.strategies': 'Bot & Strategies',
            'nav.bot': 'Bot',
            'nav.quick_trade': 'Quick Trade',
            'nav.trade': 'Trade',
            'nav.settings': 'Settings',
            'nav.pricing': 'Free access',
            'nav.contact': 'Contact',
            'nav.admin': 'Admin',
            'nav.logout': 'Logout',
            'nav.sign_in': 'Sign In',
            'nav.get_started': 'Sign Up Free',
            'nav.api_status': 'Bitkub API v4',
            'nav.api_desc': 'Encrypted keys & automated risk controls active.',
            'nav.toggle_theme': 'Toggle Appearance',

            // Plan Badges
            'plan.trial': 'Free Trial',
            'plan.pro': 'PRO Monthly',
            'plan.lifetime': 'LIFETIME',
            'plan.free': 'Free member',
            'plan.days_left': 'd left',

            // Auth / Landing (Concise)
            'auth.eyebrow': 'Free after admin approval · ฿100,000 simulation',
            'auth.eyebrow_reg': 'Free signup, admin approval required · ฿100,000 simulation',
            'auth.hero_title_1': 'Bitkub trading bots, ',
            'auth.hero_title_accent': 'calm and disciplined.',
            'auth.hero_sub': 'Run Groq AI, Smart DCA, Grid, and Rebalance around the clock, with a simulation wallet before live trading.',
            'auth.reg_title_1': 'Start using Stupid Bot ',
            'auth.reg_title_accent': 'after admin approval.',
            'auth.reg_sub': 'Create an account in seconds, test strategies on live Bitkub prices, then connect API keys when you are ready.',
            'auth.card_ai_title': 'Groq AI Trader',
            'auth.card_ai_desc': 'AI scans RSI/EMA/BB and explains every BUY/SELL signal with confidence %.',
            'auth.card_sim_title': '฿100,000 Sim Wallet',
            'auth.card_sim_desc': 'Practice manual & bot trading on live Bitkub prices with zero real risk.',
            'auth.card_low_title': 'Multi-Coin Fund & DCA',
            'auth.card_low_desc': 'Auto-rebalance multi-coin baskets and Smart DCA with RSI dip-boost.',
            'auth.card_med_title': 'Swing & Grid Trading',
            'auth.card_med_desc': 'Range-bound Grid Bots, EMA 20/50 Trend, and RSI Mean Reversion.',
            'auth.card_high_title': 'Short-Term Momentum',
            'auth.card_high_desc': 'Bollinger Breakout and Momentum Scalping guarded by Trailing Stop.',
            'auth.card_sec_title': 'Production Security',
            'auth.card_sec_desc': 'Fernet-encrypted API keys, CSRF protection, and login rate limiting.',
            'auth.badge_ai': 'NEW AI',
            'auth.badge_sim': 'FREE ฿100K',
            'auth.badge_hardened': 'Hardened',
            'auth.badge_encrypted': 'Encrypted',
            'auth.pricing_trial': 'Free 2 Months',
            'auth.pricing_pro': 'Pro ฿500/mo',
            'auth.pricing_life': 'Lifetime ฿5,000',
            'auth.view_pricing': 'View Plans',
            'auth.contact_us': 'Contact Us',
            'auth.login_title': 'Welcome Back',
            'auth.login_sub': 'Sign in to access your trading desk',
            'auth.register_title': 'Create Account',
            'auth.register_sub': 'Free signup. An admin approves the account before full access.',
            'auth.username': 'Username or Email',
            'auth.choose_username': 'Choose Username',
            'auth.username_ph': 'Enter your username or email',
            'auth.choose_username_ph': 'e.g. trader_pro',
            'auth.password': 'Password',
            'auth.set_password': 'Set Password',
            'auth.password_ph': 'Enter your password',
            'auth.set_password_ph': 'Minimum 8 characters',
            'auth.password_hint': 'Use at least 8 characters for strong account security.',
            'auth.btn_login': 'Sign In',
            'auth.btn_register': 'Create Account',
            'auth.no_account': 'New to Stupid Bot?',
            'auth.create_account': 'Create Account',
            'auth.has_account': 'Already have an account?',

            // Risk Badges
            'risk.low': 'Low Risk',
            'risk.medium': 'Medium Risk',
            'risk.high': 'High Risk',
            'risk.all': 'All',
            'horizon.long': 'Long-Term',
            'horizon.short': 'Short-Term',

            // Error Page
            'error.title': 'Something Went Wrong',
            'error.back_dashboard': 'Back to Dashboard',
            'error.back_login': 'Return to Sign In',

            // Dashboard
            'dash.title': 'Portfolio Dashboard',
            'dash.total_balance': 'Total Portfolio Value (THB)',
            'dash.live_connected': 'Bitkub Connected',
            'dash.api_offline': 'API Not Connected',
            'dash.active_bots': 'Active Bots',
            'dash.paper_bots': 'Paper Mode',
            'dash.thb_available': 'Available THB',
            'dash.assets_held': 'Assets Held',
            'dash.allocation_title': 'Asset Allocation',
            'dash.allocation_sub': 'Portfolio distribution by live THB value',
            'dash.perf_title': 'Portfolio Performance',
            'dash.perf_sub': 'Historical portfolio value (THB)',
            'dash.quick_trade': 'Quick Manual Trade',
            'dash.buy': 'Buy',
            'dash.sell': 'Sell',
            'dash.select_coin': 'Select Coin',
            'dash.amount_thb': 'Amount (THB)',
            'dash.amount_coin': 'Coin Amount',
            'dash.submit_buy': 'Place Buy Order',
            'dash.submit_sell': 'Place Sell Order',
            'dash.min_order_note': 'Bitkub minimum order is 10 THB',
            'dash.holdings': 'Asset Holdings',
            'dash.recent_activity': 'Recent Activity',
            'dash.tab_trades': 'Trades',
            'dash.tab_txns': 'Deposits / Withdrawals',
            'dash.no_trades': 'No trades recorded yet',
            'dash.no_txns': 'No deposit or withdrawal records yet',
            'dash.no_assets': 'No assets in portfolio yet',

            // Bot Control & Strategies
            'bot.title': 'Bot & Strategies',
            'bot.subtitle': 'Choose strategies by risk & horizon, or build a Multi-Coin Rebalance Fund',
            'bot.presets_title': 'Recommended Presets (One-Click)',
            'bot.presets_sub': 'Curated parameters with interactive animated guides',
            'bot.apply_preset': 'Apply Preset',
            'bot.animated_guide': 'Animated Guide',
            'bot.guide_short': 'How it works',
            'bot.create_title': 'Create / Configure Strategy',
            'bot.edit_title': 'Edit Strategy',
            'bot.active_title': 'Your Active Bots',
            'bot.history_title': 'Bot Execution History',
            'bot.strategy_type': 'Strategy Type',
            'bot.coin_pair': 'Coin Pair',
            'bot.risk_mgmt': 'Risk Management & Paper Mode',
            'bot.paper_mode': 'Paper mode',
            'bot.paper_desc': 'Simulate fills at live ticker price without sending real orders to Bitkub',
            'bot.save_bot': 'Save Strategy',
            'bot.rebalance_single': 'Single Coin',
            'bot.rebalance_fund': 'Multi-Coin Fund',
            'bot.add_coin': 'Add Coin to Fund',
            'bot.total_alloc': 'Total Allocation',
            'bot.must_equal_100': 'Must total 100%',
            'bot.fund_presets': 'Recommended Fund Mixes',
            'bot.no_bots': 'No bots configured yet. Pick a recommended preset above!',
            'bot.status_running': 'Running',
            'bot.status_paused': 'Paused',
            'bot.mode_paper': 'Paper',
            'bot.mode_live': 'Live',

            // Settings
            'settings.title': 'Settings',
            'settings.subtitle': 'Manage Bitkub API connection, security, language, and theme',
            'settings.api_section': 'Bitkub API Connection',
            'settings.api_key': 'Bitkub API Key',
            'settings.api_secret': 'Bitkub API Secret',
            'settings.test_conn': 'Test Connection',
            'settings.save_keys': 'Save API Keys',
            'settings.security_section': 'Security & Encryption',
            'settings.appearance_section': 'Appearance & Language',
            'settings.theme_mode': 'Theme Mode',
            'settings.theme_desc': 'Switch between iOS Light and Dark glass themes',
            'settings.light': 'Light',
            'settings.dark': 'Dark',
            'settings.language': 'Language',
            'settings.language_desc': 'Choose application display language',

            // Coin Picker
            'picker.search_ph': 'Search coin e.g. BTC, ETH, SOL...',
            'picker.no_results': 'No matching coins found',
            'picker.select_coin': 'Select coin...',
            'picker.live_price': 'Live',

            // Strategy Guide Modal
            'guide.modal_title': 'Interactive Strategy Guide',
            'guide.how_it_works': 'How It Works',
            'guide.best_for': 'Best For',
            'guide.pros': 'Strengths',
            'guide.risks': 'Risks & Cautions',
            'guide.apply_btn': 'Apply Recommended Preset',
            'guide.close': 'Close',

            // Groq AI
            'ai.title': 'Groq AI Market Analyzer',
            'ai.subtitle': 'Pick any coin for instant AI BUY/SELL/HOLD decision, confidence & SL/TP',
            'ai.analyze_btn': 'Analyze with AI',
            'ai.analyzing': 'Analyzing...',
            'ai.confidence': 'AI Confidence',
            'ai.min_confidence': 'Min Confidence (%)',
            'ai.model': 'AI Model',
            'ai.last_reason': 'Latest AI Reasoning',
            'ai.action': 'Decision',

            // Per-Bot PnL
            'pnl.title': 'Per-Bot Profit & Loss',
            'pnl.subtitle': 'Real-time performance of every bot',
            'pnl.total_pnl': 'Total Bot PnL',
            'pnl.win_rate': 'Win Rate',
            'pnl.trades': 'Trades',
            'pnl.invested': 'Invested',
            'pnl.best_bot': 'Top Performing Bot',
            'pnl.no_data': 'No bot PnL data recorded yet',

            // Simulation Wallet
            'sim.title': 'Simulation Wallet',
            'sim.live_tab': 'Live (Bitkub)',
            'sim.sim_tab': 'Simulation (฿100k)',
            'sim.balance': 'Virtual THB Cash',
            'sim.total_value': 'Total Sim Value',
            'sim.reset_btn': 'Reset ฿100,000',
            'sim.mode_badge': 'Practice Mode',

            // Market Opportunity Radar
            'radar.title': 'Market Opportunity Radar',
            'radar.gainers': 'Top Gainers',
            'radar.dips': 'Dip Watch',

            // Pricing & Auto-Payment
            'pricing.title': 'Free access',
            'pricing.subtitle': 'Sign up once and use every feature. No monthly plans and no credits.',
            'pricing.trial_name': '2-Month Free Trial',
            'pricing.trial_price': '฿0',
            'pricing.trial_period': '60 days for every new account',
            'pricing.pro_name': 'Pro Monthly',
            'pricing.pro_price': '฿500',
            'pricing.pro_period': '/ month',
            'pricing.life_name': 'Lifetime Access',
            'pricing.life_price': '฿5,000',
            'pricing.life_period': 'One-time payment forever',
            'pricing.popular': 'Best Value',
            'pricing.select_btn': 'Choose Plan',
            'pricing.current_plan': 'Current Active Plan',
            'pricing.checkout_title': 'Free for members',
            'pricing.scan_qr': 'Sign up once and use every feature',
            'pricing.sandbox_pay': 'Payments are disabled',

            // Contact
            'contact.title': 'Contact Support',
            'contact.subtitle': 'Questions about setup, strategies, or a technical issue? Send us a message.',
            'contact.name': 'Your Name',
            'contact.email': 'Email Address',
            'contact.subject': 'Subject',
            'contact.message': 'Message',
            'contact.send_btn': 'Send Message',
            'contact.channels': 'Direct Support Channels',

            // Admin
            'admin.title': 'Admin Control Center',
            'admin.users': 'Users',
            'admin.payments': 'Payments',
            'admin.inbox': 'Contact Inbox',
            'admin.settings': 'Platform Settings',

            // Sidebar Groups, Mobile Tabs & More Sheet
            'nav.group_overview': 'Overview',
            'nav.group_trading': 'Trading',
            'nav.group_account': 'Account',
            'nav.home': 'Home',
            'nav.community': 'Community',
            'nav.community_short': 'Social',
            'nav.simulation': 'Sim Studio',
            'nav.octobot': 'OctoBot Hub',
            'nav.wallets': 'Wallets',
            'nav.wallets_short': 'Wallets',
            'nav.my_profile': 'My Profile',
            'nav.profile': 'Profile',
            'nav.more': 'More',
            'nav.more_title': 'All Menus',
            'nav.octobot_line': 'OctoBot & LINE OA',

            // Wallets
            'wallets.title': 'Multi-Wallet Vaults',
            'wallets.subtitle': 'Allocate capital per strategy and cap bot spending',
            'wallets.create_btn': 'New Vault',
            'wallets.transfer_btn': 'Transfer Funds',
            'wallets.total_allocated': 'Total Allocated',

            // Simulation Studio
            'sim.studio_title': 'Simulation Studio',
            'sim.studio_sub': 'Practice trading & run bots with virtual ฿100,000 on live Bitkub prices',
            'sim.quick_trade': 'Quick Sim Trade',
            'sim.holdings': 'Sim Holdings',
            'sim.history': 'Sim Trade History',
            'sim.reset_confirm': 'Reset simulation wallet back to ฿100,000?',

            // OctoBot & LINE OA
            'octobot.title': 'OctoBot Hub & LINE OA',
            'octobot.subtitle': 'Signal evaluators, TradingView Webhooks & LINE OA Chatbot',
            'octobot.evaluator': 'Evaluator Matrix',
            'octobot.webhooks': 'TradingView Webhooks',
            'octobot.line_title': 'LINE OA Chatbot & Morning AI Briefing',
            'octobot.line_save': 'Save LINE Settings',
            'octobot.line_test': 'Send Test Flex Menu',
            'octobot.line_morning': 'Send Morning Briefing Now',
            'octobot.line_rich_menu': 'Install 6-Tile LINE Rich Menu',
            'octobot.line_configured': 'Configured',
            'octobot.line_pending': 'Not Set',

            // Community & Profile
            'community.title': 'Trading Community',
            'community.subtitle': 'Share trade ideas, strategies, and market views with members',
            'community.composer_ph': 'Share a trade idea, strategy, or market view...',
            'community.post_btn': 'Post',
            'community.filter_all': 'All',
            'community.filter_following': 'Following',
            'community.filter_bullish': 'Bullish',
            'community.filter_top': 'Top',
            'community.top_traders': 'Top Active Traders',
            'community.trending_coins': 'Trending Coins',
            'profile.edit_btn': 'Edit Profile',
            'profile.follow': 'Follow',
            'profile.following': 'Following',
            'profile.followers': 'Followers',
            'profile.posts': 'Posts',
            'profile.active_bots': 'Active Bots',
            'profile.save_btn': 'Save Profile',

            // Onboarding Checklist
            'onboarding.title': 'Get Started in 3 Steps',
            'onboarding.subtitle': 'Complete setup for automated trading in minutes',
            'onboarding.step1': 'Try ฿100,000 Simulation Studio',
            'onboarding.step2': 'Connect Bitkub API or LINE OA',
            'onboarding.step3': 'Say hello in the Community',
            'onboarding.dismiss': 'Dismiss',

            // Referral, Circuit Breaker, Auth & Pricing Extras
            'settings.circuit_title': 'Global Circuit Breaker (Daily Max Loss)',
            'settings.circuit_desc': 'Automatically pause live BUY orders if daily realized loss exceeds limit',
            'settings.referral_title': 'Invite friends',
            'settings.referral_desc': 'Share your invite link. After admin approval, the whole site is free.',
            'settings.copy_link': 'Copy Link',
            'auth.forgot_password': 'Forgot password?',
            'auth.forgot_title': 'Reset Password',
            'auth.reset_title': 'Set New Password',
            'auth.referral_code': 'Referral Code (Optional)',
            'auth.referral_ph': 'e.g. KB1A2B3C',
            'auth.preview_disclaimer': 'Simulated Preview',
            'pricing.compare_title': 'Compare Plans',
            'pricing.faq_title': 'Frequently Asked Questions',
            'pricing.receipt_btn': 'Print Receipt',

            // Common Confirm / Actions
            'common.confirm': 'Confirm',
            'common.cancel': 'Cancel',
            'common.ok': 'OK',
            'common.delete': 'Delete',

            // Missing Keys Alignment (admin, contact, dashboard, pricing, notifications, line)
            'admin.subtitle': 'Manage members, inbox, and platform settings',
            'admin.total_users': 'Total Users',
            'admin.active_plans': 'Active members',
            'admin.active_bots': 'Active Bots',
            'admin.revenue': 'Total Revenue',
            'admin.pending_pay': 'Pending Slips',
            'admin.unread_msg': 'Unread Messages',
            'contact.channels_title': 'Direct Support Channels',
            'contact.form_title': 'Send Us a Message',
            'contact.response_time': 'Typically replies within 24 hours',
            'contact.submit': 'Send Message',
            'onboard.badge': 'Quick Start',
            'pnl.section_title': 'Per-Bot Profit & Loss',
            'pnl.section_sub': 'Track ROI, win rate, and trade count for every bot',
            'sim.reset': 'Reset ฿100,000',
            'sim.tab': 'Sim ฿100k',
            'pricing.badge': 'Pricing Plans',
            'pricing.trial_badge': '60 Days Free',
            'pricing.trial_title': '2-Month Free Trial',
            'pricing.pro_badge': 'Popular',
            'pricing.pro_title': 'Pro Monthly',
            'pricing.choose_pro': 'Choose Pro Monthly',
            'pricing.life_badge': 'Best Value',
            'pricing.life_title': 'Lifetime Access',
            'pricing.choose_life': 'Choose Lifetime',
            'notif.title': 'Notifications',
            'notif.loading': 'Loading...',
            'notif.empty': 'No notifications yet',
            'settings.clear_keys': 'Disconnect / Clear API Keys',
            'nav.smart_trade': 'SmartTrade',
            'smart.title': 'SmartTrade Terminal',
            'smart.subtitle': 'Multi-step Split TP1/TP2/TP3, Trailing Take Profit & Breakeven Stop-Loss',
            'smart.open_btn': 'Create SmartTrade',
            'smart.ai_suggest': 'Groq AI Entry + TP/SL',
            'smart.active_title': 'Active',
            'smart.history_title': 'History',
            'smart.breakeven': 'Move SL to Breakeven after TP1',
            'smart.close_market': 'Close at Market'
        }
    };

    function getLang() {
        let saved = null;
        try { saved = localStorage.getItem(LANG_KEY); } catch (_) {}
        return saved === 'en' ? 'en' : 'th';
    }

    function t(key, fallback) {
        const lang = getLang();
        if (DICT[lang] && Object.prototype.hasOwnProperty.call(DICT[lang], key)) {
            return DICT[lang][key];
        }
        if (DICT.th && Object.prototype.hasOwnProperty.call(DICT.th, key)) {
            return DICT.th[key];
        }
        return fallback !== undefined ? fallback : key;
    }

    function updateSwitchers(lang) {
        document.querySelectorAll('[data-lang-switch]').forEach((btn) => {
            const btnLang = btn.getAttribute('data-lang-switch');
            btn.classList.toggle('active', btnLang === lang);
            btn.setAttribute('aria-pressed', String(btnLang === lang));
        });
    }

    function apply(root) {
        const scope = root || document;
        const lang = getLang();
        document.documentElement.setAttribute('lang', lang);

        scope.querySelectorAll('[data-i18n]').forEach((el) => {
            const key = el.getAttribute('data-i18n');
            if (!key) return;
            const val = t(key);
            if (val !== key) {
                el.textContent = val;
            }
        });

        scope.querySelectorAll('[data-i18n-placeholder]').forEach((el) => {
            const key = el.getAttribute('data-i18n-placeholder');
            if (!key) return;
            const val = t(key);
            if (val !== key) {
                el.setAttribute('placeholder', val);
            }
        });

        scope.querySelectorAll('[data-i18n-title]').forEach((el) => {
            const key = el.getAttribute('data-i18n-title');
            if (!key) return;
            const val = t(key);
            if (val !== key) {
                el.setAttribute('title', val);
            }
        });

        updateSwitchers(lang);
    }

    function setLang(lang) {
        const normalized = lang === 'en' ? 'en' : 'th';
        try { localStorage.setItem(LANG_KEY, normalized); } catch (_) {}
        apply(document);
        window.dispatchEvent(new CustomEvent('langchange', { detail: { lang: normalized } }));
    }

    window.I18N = {
        getLang,
        setLang,
        t,
        apply,
        dict: DICT
    };

    document.addEventListener('DOMContentLoaded', function () {
        apply(document);

        document.addEventListener('click', function (e) {
            const btn = e.target.closest('[data-lang-switch]');
            if (!btn) return;
            e.preventDefault();
            setLang(btn.getAttribute('data-lang-switch'));
        });
    });
})();
