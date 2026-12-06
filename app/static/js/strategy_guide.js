/* ==========================================================================
   Bitkub Bot — Interactive Animated Strategy Guide Modal (strategy_guide.js)
   Smooth animated SVG visualizations + Bilingual TH/EN explanations
   ========================================================================== */

(function () {
    'use strict';

    const STRATEGIES = [
        {
            id: 'LLM_AI',
            risk: 'MEDIUM',
            th: {
                name: 'Groq AI Trader (เทรดด้วย AI อัจฉริยะ)',
                badge: 'AI วิเคราะห์สด • ปรับตามความเสี่ยง',
                how: 'ส่งข้อมูลกราฟราคา, RSI(14), EMA 20/50, Bollinger Bands และแนวโน้มตลาดล่าสุดให้ Groq LLM วิเคราะห์แบบเรียลไทม์ จากนั้นคำนวณความมั่นใจ (0-100%) และส่งคำสั่งซื้อ/ขายพร้อม SL/TP อัตโนมัติเมื่อความมั่นใจผ่านเกณฑ์ที่คุณตั้งไว้',
                best: 'ผู้ที่ต้องการให้ AI ช่วยประเมินภาพรวมหลายอินดิเคเตอร์พร้อมกัน และอธิบายเหตุผลทุกไม้เป็นภาษาไทย',
                pros: 'วิเคราะห์หลายปัจจัยพร้อมกัน มีคะแนนความมั่นใจและเหตุผลชัดเจน ป้องกันพอร์ตด้วย SL/TP',
                risks: 'การตัดสินใจของ AI ขึ้นอยู่กับข้อมูลย้อนหลัง ควรตั้งค่าความมั่นใจขั้นต่ำ (>=70%) และทดสอบในโหมดจำลองก่อน'
            },
            en: {
                name: 'Groq AI Trader (LLM Market Intelligence)',
                badge: 'Live AI • Adaptive Risk',
                how: 'Feeds live price action, RSI(14), EMA(20/50), Bollinger Bands, and position context to Groq LLM. Outputs structured BUY/SELL/HOLD decisions with a 0-100% confidence score and executes only when confidence meets your threshold.',
                best: 'Traders who want multi-indicator AI synthesis with clear Thai/English reasoning on every signal.',
                pros: 'Combines technical indicators holistically, logs plain-language rationale, and enforces SL/TP.',
                risks: 'AI signals can still be wrong in sudden news spikes; keep min confidence >=70% and test in Paper Mode.'
            },
            svg: function () {
                return `
                <svg viewBox="0 0 420 180" class="sg-svg" aria-label="Groq AI Trader Animation">
                    <defs>
                        <linearGradient id="sgAiGlow" x1="0" y1="0" x2="1" y2="1">
                            <stop offset="0%" stop-color="#007AFF"/>
                            <stop offset="100%" stop-color="#00D4FF"/>
                        </linearGradient>
                    </defs>
                    <!-- Left Candles being scanned -->
                    <rect x="34" y="108" width="12" height="28" rx="3" fill="#64748b" opacity="0.65"/>
                    <rect x="54" y="96" width="12" height="36" rx="3" fill="#30D158" class="sg-candle"/>
                    <rect x="74" y="84" width="12" height="40" rx="3" fill="#30D158" class="sg-candle" style="animation-delay:0.2s"/>
                    <rect x="94" y="92" width="12" height="26" rx="3" fill="#FF453A" class="sg-candle" style="animation-delay:0.4s"/>
                    <rect x="114" y="68" width="12" height="44" rx="3" fill="#30D158" class="sg-candle" style="animation-delay:0.6s"/>
                    <!-- Neural scan lines -->
                    <path d="M130,86 L186,62 M130,96 L186,92 M130,108 L186,122" stroke="#00D4FF" stroke-width="1.8" stroke-dasharray="4 3" class="sg-flow-arrow"/>
                    <!-- Central AI Neural Core -->
                    <circle cx="212" cy="92" r="32" fill="rgba(0,122,255,0.16)" class="sg-pulse-ring"/>
                    <circle cx="212" cy="92" r="24" fill="url(#sgAiGlow)"/>
                    <text x="212" y="96" fill="#ffffff" font-size="11" font-weight="800" text-anchor="middle" font-family="Prompt, sans-serif">AI</text>
                    <text x="212" y="138" class="sg-label" text-anchor="middle">CONFIDENCE 87%</text>
                    <!-- Output Signal -->
                    <path d="M238,92 L302,68" stroke="#30D158" stroke-width="2.6" stroke-dasharray="5 3" class="sg-flow-arrow"/>
                    <path d="M238,92 L302,118" stroke="#FF453A" stroke-width="1.6" stroke-opacity="0.45" stroke-dasharray="4 4"/>
                    <rect x="306" y="48" width="84" height="34" rx="10" fill="rgba(48,209,88,0.18)" stroke="#30D158" stroke-width="1.5"/>
                    <text x="348" y="69" class="sg-label-green" text-anchor="middle">BUY + SL/TP</text>
                    <rect x="306" y="102" width="84" height="30" rx="10" fill="rgba(255,69,58,0.12)" stroke="#FF453A" stroke-opacity="0.45" stroke-width="1.2"/>
                    <text x="348" y="121" class="sg-label-red" text-anchor="middle">SELL / HOLD</text>
                </svg>`;
            }
        },
        {
            id: 'DCA',
            risk: 'LOW',
            th: {
                name: 'Smart DCA (สะสมอัตโนมัติ)',
                badge: 'ความเสี่ยงต่ำ • ระยะยาว',
                how: 'ระบบจะทยอยซื้อเหรียญตามรอบเวลาที่กำหนด (เช่น รายวัน/รายสัปดาห์) ช่วยถัวเฉลี่ยต้นทุนโดยไม่ต้องเดาจังหวะตลาด และจะเพิ่มน้ำหนักการซื้อ 1.25 เท่าอัตโนมัติเมื่อ RSI ต่ำกว่า 35 (จังหวะย่อตัว)',
                best: 'ผู้ที่ต้องการออมคริปโตระยะยาว ไม่มีเวลาเฝ้ากราฟ และต้องการลดความเสี่ยงจากความผันผวน',
                pros: 'วินัยสูง ถัวเฉลี่ยต้นทุนได้ดี ซื้อของถูกได้มากขึ้นตอนตลาดย่อ',
                risks: 'หากเหรียญเป็นขาลงระยะยาวต่อเนื่อง พอร์ตอาจติดลบชั่วคราวจนกว่าตลาดจะฟื้นตัว'
            },
            en: {
                name: 'Smart DCA (Auto-Accumulate)',
                badge: 'Low Risk • Long-Term',
                how: 'Buys a fixed THB amount on your schedule (daily/weekly/monthly) to average your entry cost, and automatically boosts buy size by 1.25x whenever RSI drops below 35 (dip boost).',
                best: 'Long-term investors who want disciplined accumulation without timing the market.',
                pros: 'Removes emotion, smooths volatility, and accumulates extra on oversold dips.',
                risks: 'Drawdowns can persist during extended bear markets until price recovers.'
            },
            svg: function () {
                return `
                <svg viewBox="0 0 420 180" class="sg-svg" aria-label="Smart DCA Animation">
                    <defs>
                        <linearGradient id="sgDcaFill" x1="0" y1="0" x2="0" y2="1">
                            <stop offset="0%" stop-color="#007AFF" stop-opacity="0.28"/>
                            <stop offset="100%" stop-color="#007AFF" stop-opacity="0"/>
                        </linearGradient>
                    </defs>
                    <g class="sg-grid-lines">
                        <line x1="20" y1="40" x2="400" y2="40"/><line x1="20" y1="90" x2="400" y2="90"/><line x1="20" y1="140" x2="400" y2="140"/>
                    </g>
                    <path d="M25,115 C75,115 95,68 135,78 C175,88 195,138 235,132 C275,126 305,64 345,58 C375,54 390,42 400,38 L400,160 L25,160 Z" fill="url(#sgDcaFill)"/>
                    <path class="sg-draw-line" d="M25,115 C75,115 95,68 135,78 C175,88 195,138 235,132 C275,126 305,64 345,58 C375,54 390,42 400,38" fill="none" stroke="#007AFF" stroke-width="3" stroke-linecap="round"/>
                    <!-- Periodic DCA dots -->
                    <circle cx="75" cy="96" r="5" fill="#30D158" class="sg-pulse-dot" style="animation-delay:0.2s"/>
                    <text x="75" y="84" class="sg-label" text-anchor="middle">BUY</text>
                    <circle cx="150" cy="84" r="5" fill="#30D158" class="sg-pulse-dot" style="animation-delay:0.7s"/>
                    <text x="150" y="72" class="sg-label" text-anchor="middle">BUY</text>
                    <!-- RSI Dip Boost -->
                    <circle cx="230" cy="133" r="14" fill="rgba(48,209,88,0.22)" class="sg-pulse-ring"/>
                    <circle cx="230" cy="133" r="7" fill="#30D158"/>
                    <text x="230" y="158" class="sg-label-green" text-anchor="middle">RSI&lt;35 • 1.25x DIP</text>
                    <circle cx="315" cy="72" r="5" fill="#30D158" class="sg-pulse-dot" style="animation-delay:1.4s"/>
                    <text x="315" y="60" class="sg-label" text-anchor="middle">BUY</text>
                </svg>`;
            }
        },
        {
            id: 'REBALANCE',
            risk: 'LOW',
            th: {
                name: 'Multi-Coin Fund Rebalance (กองทุนปรับสมดุล)',
                badge: 'ความเสี่ยงต่ำ • ระยะยาว',
                how: 'บริหารพอร์ตเหมือนกองทุนดัชนี! กำหนดสัดส่วนเป้าหมายของหลายเหรียญ (เช่น BTC 50% / ETH 30% / THB 20%) เมื่อเหรียญใดราคาพุ่งเกินสัดส่วน บอทจะขายทำกำไรส่วนเกินและนำไปซื้อเหรียญที่ราคาย่อตัวให้อัตโนมัติ',
                best: 'นักลงทุนที่ต้องการกระจายความเสี่ยงหลายเหรียญ และเก็บกำไรเป็นรอบๆ แบบ "ขายแพง-ซื้อถูก" อัตโนมัติ',
                pros: 'กระจายความเสี่ยงดีเยี่ยม บังคับขายทำกำไรเมื่อเหรียญพุ่ง และช้อนซื้อตอนย่อ',
                risks: 'หากเหรียญใดพุ่งแรงมาก การปรับสมดุลจะทยอยขายบางส่วนเพื่อรักษาวินัยสัดส่วน'
            },
            en: {
                name: 'Multi-Coin Fund Rebalance',
                badge: 'Low Risk • Long-Term',
                how: 'Manages multiple coins as one unified fund (e.g. BTC 50% / ETH 30% / THB 20%). When a coin rallies above its target weight, the bot sells the overweight portion first and buys underweight coins automatically.',
                best: 'Portfolio builders who want diversified multi-coin exposure with systematic buy-low, sell-high discipline.',
                pros: 'Diversifies risk across coins, locks in gains on pumps, and automatically buys dips.',
                risks: 'Trims runaway winners periodically to keep target portfolio balance intact.'
            },
            svg: function () {
                return `
                <svg viewBox="0 0 420 180" class="sg-svg" aria-label="Rebalance Animation">
                    <line x1="30" y1="145" x2="390" y2="145" stroke="currentColor" stroke-opacity="0.2" stroke-width="1.5"/>
                    <!-- Target dashed markers -->
                    <line x1="65" y1="65" x2="125" y2="65" stroke="#F7931A" stroke-dasharray="4 3" stroke-width="1.5"/>
                    <line x1="175" y1="88" x2="235" y2="88" stroke="#627EEA" stroke-dasharray="4 3" stroke-width="1.5"/>
                    <line x1="285" y1="108" x2="345" y2="108" stroke="#007AFF" stroke-dasharray="4 3" stroke-width="1.5"/>
                    <!-- Animated Bars -->
                    <rect x="75" y="45" width="40" height="100" rx="8" fill="#F7931A" class="sg-rebal-bar-1"/>
                    <rect x="185" y="102" width="40" height="43" rx="8" fill="#627EEA" class="sg-rebal-bar-2"/>
                    <rect x="295" y="108" width="40" height="37" rx="8" fill="#007AFF" class="sg-rebal-bar-3"/>
                    <!-- Flow Arrow -->
                    <path d="M122,52 Q155,30 182,72" fill="none" stroke="#30D158" stroke-width="2.5" stroke-dasharray="5 3" class="sg-flow-arrow"/>
                    <text x="155" y="32" class="sg-label-green" text-anchor="middle">SELL → BUY</text>
                    <text x="95" y="164" class="sg-label" text-anchor="middle">BTC 50%</text>
                    <text x="205" y="164" class="sg-label" text-anchor="middle">ETH 30%</text>
                    <text x="315" y="164" class="sg-label" text-anchor="middle">THB 20%</text>
                </svg>`;
            }
        },
        {
            id: 'VALUE_AVG',
            risk: 'LOW',
            th: {
                name: 'Value Averaging (ช้อนซื้อใต้เส้น EMA50)',
                badge: 'ความเสี่ยงต่ำ • ระยะยาว',
                how: 'เปรียบเทียบราคาปัจจุบันกับเส้นค่าเฉลี่ย EMA50 เมื่อราคาต่ำกว่า EMA50 บอทจะเพิ่มยอดซื้อให้มากขึ้นเพื่อเก็บของถูก และจะหยุดซื้อชั่วคราวเมื่อราคาพุ่งเกินค่าเฉลี่ยมากเกินไป (Overheated)',
                best: 'นักลงทุนระยะยาวที่ไม่อยากไล่ซื้อตอนราคาแพง แต่อยากเก็บของเพิ่มตอนตลาดกลัว',
                pros: 'ได้ต้นทุนเฉลี่ยต่ำกว่า DCA ทั่วไป และไม่ติดดอยตอนราคาพุ่งร้อนแรง',
                risks: 'ในช่วงตลาดขาขึ้นแรงต่อเนื่อง บอทอาจพักการซื้อและตกรถบางจังหวะได้'
            },
            en: {
                name: 'Value Averaging (Fear-Dip Accumulator)',
                badge: 'Low Risk • Long-Term',
                how: 'Compares live price against the EMA50 baseline. Accumulates heavier when price trades below EMA50 (fear/discount zone) and pauses buys when price overheats far above EMA50.',
                best: 'Value-minded accumulators who avoid chasing rallies and prefer buying discounts.',
                pros: 'Lower average entry cost than fixed DCA and avoids buying overheated tops.',
                risks: 'May stay paused during parabolic uptrends when price stays above EMA50.'
            },
            svg: function () {
                return `
                <svg viewBox="0 0 420 180" class="sg-svg" aria-label="Value Averaging Animation">
                    <!-- EMA50 line -->
                    <line x1="25" y1="90" x2="395" y2="90" stroke="#FF9F0A" stroke-width="2" stroke-dasharray="6 4"/>
                    <text x="385" y="83" class="sg-label-amber" text-anchor="end">EMA 50</text>
                    <!-- Overheated & Discount zones -->
                    <rect x="25" y="25" width="370" height="65" fill="rgba(255,159,10,0.06)"/>
                    <rect x="25" y="90" width="370" height="68" fill="rgba(48,209,88,0.07)"/>
                    <path class="sg-draw-line" d="M25,65 C80,35 125,45 160,92 C195,142 235,148 270,115 C305,82 340,48 395,55" fill="none" stroke="#007AFF" stroke-width="3" stroke-linecap="round"/>
                    <circle cx="95" cy="48" r="5" fill="#FF9F0A"/>
                    <text x="95" y="37" class="sg-label-amber" text-anchor="middle">PAUSE</text>
                    <circle cx="215" cy="136" r="10" fill="#30D158" class="sg-pulse-dot"/>
                    <text x="215" y="162" class="sg-label-green" text-anchor="middle">VALUE BUY (2x)</text>
                    <circle cx="265" cy="120" r="6" fill="#30D158" class="sg-pulse-dot" style="animation-delay:0.6s"/>
                </svg>`;
            }
        },
        {
            id: 'RSI',
            risk: 'MEDIUM',
            th: {
                name: 'RSI Mean Reversion (ซื้อเขตขายมากเกิน)',
                badge: 'ความเสี่ยงกลาง • สวิงเทรด',
                how: 'ใช้ดัชนี RSI ร่วมกับฟิลเตอร์แนวโน้ม EMA เมื่อ RSI ลดต่ำกว่าโซน Oversold (เช่น 30) บอทจะเข้าซื้อเพื่อรอดีดตัว และขายทำกำไรเมื่อ RSI ขึ้นถึงโซน Overbought (เช่น 70) หรือเมื่อชน Stop-Loss / Take-Profit',
                best: 'สายสวิงเทรดที่ชอบจับจังหวะเด้งกลับในตลาดที่มีรอบขึ้นลงชัดเจน',
                pros: 'จับจังหวะกลับตัวแม่นยำ มีระบบกรองเทรนด์และ SL/TP คุมความเสี่ยง',
                risks: 'ในตลาดขาลงดิ่งแรง RSI อาจต่ำค้างนาน ควรตั้ง Stop-Loss เสมอ'
            },
            en: {
                name: 'RSI Mean Reversion',
                badge: 'Medium Risk • Swing',
                how: 'Combines RSI oscillator with an EMA trend filter. Buys when RSI dips into oversold territory (<30) and exits when RSI rebounds to overbought (>70) or hits Stop-Loss / Take-Profit.',
                best: 'Swing traders targeting bounce-backs in oscillating markets.',
                pros: 'Clean mean-reversion timing protected by trend filter and SL/TP guards.',
                risks: 'RSI can stay oversold during sharp crashes; always configure Stop-Loss.'
            },
            svg: function () {
                return `
                <svg viewBox="0 0 420 180" class="sg-svg" aria-label="RSI Animation">
                    <!-- Overbought / Oversold bands -->
                    <rect x="25" y="26" width="370" height="32" fill="rgba(255,69,58,0.10)"/>
                    <rect x="25" y="124" width="370" height="32" fill="rgba(48,209,88,0.10)"/>
                    <line x1="25" y1="58" x2="395" y2="58" stroke="#FF453A" stroke-dasharray="4 4" stroke-width="1.3"/>
                    <line x1="25" y1="124" x2="395" y2="124" stroke="#30D158" stroke-dasharray="4 4" stroke-width="1.3"/>
                    <text x="390" y="52" class="sg-label-red" text-anchor="end">RSI 70 (SELL)</text>
                    <text x="390" y="140" class="sg-label-green" text-anchor="end">RSI 30 (BUY)</text>
                    <path class="sg-draw-line" d="M25,95 C65,110 85,146 120,140 C165,132 190,42 230,44 C270,46 290,144 330,136 C360,130 378,72 395,62" fill="none" stroke="#BF5AF2" stroke-width="3" stroke-linecap="round"/>
                    <circle cx="115" cy="140" r="6" fill="#30D158" class="sg-pulse-dot"/>
                    <text x="115" y="166" class="sg-label-green" text-anchor="middle">BUY</text>
                    <circle cx="228" cy="44" r="6" fill="#FF453A" class="sg-pulse-dot" style="animation-delay:0.8s"/>
                    <text x="228" y="34" class="sg-label-red" text-anchor="middle">SELL</text>
                    <circle cx="326" cy="136" r="6" fill="#30D158" class="sg-pulse-dot" style="animation-delay:1.4s"/>
                </svg>`;
            }
        },
        {
            id: 'TREND_EMA',
            risk: 'MEDIUM',
            th: {
                name: 'EMA 20/50 Trend Follower (ตามเทรนด์)',
                badge: 'ความเสี่ยงกลาง • สวิงเทรด',
                how: 'ตรวจจับจุดตัด Golden Cross เมื่อเส้น EMA เร็ว (20) ตัดขึ้นเหนือเส้น EMA ช้า (50) เพื่อเข้าซื้อตามเทรนด์ขาขึ้น และปล่อยกำไรวิ่งพร้อมระบบ Trailing Stop ล็อกกำไรเมื่อราคาเริ่มกลับตัว',
                best: 'เทรดเดอร์ที่ต้องการรันเทรนด์ขาขึ้นรอบใหญ่โดยไม่ต้องเฝ้ากราฟทั้งวัน',
                pros: 'จับรอบขาขึ้นใหญ่ได้ดีเยี่ยม มี Trailing Stop ช่วยล็อกกำไรอัตโนมัติ',
                risks: 'หากตลาดออกข้าง (Sideways) เส้น EMA อาจตัดไปมาทำให้เกิดสัญญาณหลอกได้'
            },
            en: {
                name: 'EMA 20/50 Trend Follower',
                badge: 'Medium Risk • Swing',
                how: 'Enters when fast EMA(20) crosses above slow EMA(50) (Golden Cross) to ride directional uptrends, and protects profits with an automatic Trailing Stop and Death Cross exit.',
                best: 'Trend riders looking to capture major multi-day or multi-week swings.',
                pros: 'Captures big trend moves while Trailing Stop locks in unrealized gains.',
                risks: 'Choppy sideways markets can trigger whipsaw crosses.'
            },
            svg: function () {
                return `
                <svg viewBox="0 0 420 180" class="sg-svg" aria-label="EMA Trend Animation">
                    <!-- Slow EMA 50 -->
                    <path d="M25,130 C110,126 190,114 275,92 C330,78 365,68 395,62" fill="none" stroke="#FF9F0A" stroke-width="2.5" stroke-dasharray="6 3"/>
                    <!-- Fast EMA 20 -->
                    <path class="sg-draw-line" d="M25,148 C95,142 135,122 175,108 C220,92 265,58 315,44 C350,34 375,38 395,46" fill="none" stroke="#007AFF" stroke-width="3.2" stroke-linecap="round"/>
                    <!-- Golden Cross highlight -->
                    <circle cx="164" cy="112" r="14" fill="rgba(48,209,88,0.2)" class="sg-pulse-ring"/>
                    <circle cx="164" cy="112" r="6" fill="#30D158"/>
                    <text x="164" y="144" class="sg-label-green" text-anchor="middle">GOLDEN CROSS</text>
                    <!-- Trailing Stop -->
                    <line x1="275" y1="60" x2="395" y2="60" stroke="#FF453A" stroke-width="1.6" stroke-dasharray="3 3"/>
                    <text x="390" y="28" class="sg-label" text-anchor="end">EMA 20</text>
                    <text x="390" y="76" class="sg-label-amber" text-anchor="end">EMA 50</text>
                </svg>`;
            }
        },
        {
            id: 'GRID',
            risk: 'MEDIUM',
            th: {
                name: 'Automated Grid Trading (บอทกริดเก็บรอบ)',
                badge: 'ความเสี่ยงกลาง • เก็บกำไรไซด์เวย์',
                how: 'แบ่งช่วงราคา (Grid Lower - Upper) ออกเป็นขั้นบันไดหลายระดับ เมื่อราคาย่อลงแตะเส้นกริดสีเขียว บอทจะซื้อสะสม และเมื่อราคาเด้งขึ้นแตะเส้นสีแดงด้านบน บอทจะขายเก็บกำไรส่วนต่างวนไปเรื่อยๆ',
                best: 'ตลาดที่เคลื่อนไหวแกว่งตัวออกข้าง (Sideways) มีกรอบราคาชัดเจน',
                pros: 'สร้างกระแสเงินสด/กำไรเล็กๆ ได้ต่อเนื่องแม้ตลาดไม่เป็นขาขึ้น',
                risks: 'หากราคาหลุดกรอบล่างแรงๆ อาจถือเหรียญค้างไว้ ควรตั้งกรอบและ Stop-Loss ให้เหมาะสม'
            },
            en: {
                name: 'Automated Grid Trading',
                badge: 'Medium Risk • Range',
                how: 'Divides your price range (Grid Lower to Upper) into evenly spaced levels. Automatically buys at lower green grid lines and sells at upper red grid lines as price oscillates.',
                best: 'Sideways or range-bound markets with frequent price bounces.',
                pros: 'Harvests repeated spread profits without needing a strong bull trend.',
                risks: 'Price breaking below the lower grid boundary causes drawdown; set a Stop-Loss.'
            },
            svg: function () {
                return `
                <svg viewBox="0 0 420 180" class="sg-svg" aria-label="Grid Trading Animation">
                    <line x1="30" y1="36" x2="390" y2="36" stroke="#FF453A" stroke-width="1.4" stroke-dasharray="4 3"/>
                    <line x1="30" y1="68" x2="390" y2="68" stroke="#FF453A" stroke-width="1.2" stroke-dasharray="4 3" stroke-opacity="0.7"/>
                    <line x1="30" y1="104" x2="390" y2="104" stroke="#30D158" stroke-width="1.2" stroke-dasharray="4 3" stroke-opacity="0.7"/>
                    <line x1="30" y1="138" x2="390" y2="138" stroke="#30D158" stroke-width="1.4" stroke-dasharray="4 3"/>
                    <text x="34" y="31" class="sg-label-red">SELL GRID</text>
                    <text x="34" y="153" class="sg-label-green">BUY GRID</text>
                    <path class="sg-draw-line" d="M35,104 L90,68 L145,138 L200,68 L255,104 L310,36 L365,104" fill="none" stroke="#007AFF" stroke-width="3" stroke-linejoin="round" stroke-linecap="round"/>
                    <circle cx="90" cy="68" r="5" fill="#FF453A" class="sg-pulse-dot"/>
                    <circle cx="145" cy="138" r="5" fill="#30D158" class="sg-pulse-dot" style="animation-delay:0.4s"/>
                    <circle cx="200" cy="68" r="5" fill="#FF453A" class="sg-pulse-dot" style="animation-delay:0.8s"/>
                    <circle cx="310" cy="36" r="5" fill="#FF453A" class="sg-pulse-dot" style="animation-delay:1.2s"/>
                </svg>`;
            }
        },
        {
            id: 'BREAKOUT',
            risk: 'HIGH',
            th: {
                name: 'Volatility Breakout (ทะลุกรอบ Bollinger)',
                badge: 'ความเสี่ยงสูง • ระยะสั้น',
                how: 'เฝ้ารอจังหวะที่กรอบ Bollinger Bands บีบตัวแคบลง (สะสมพลัง) แล้วเข้าซื้อทันทีเมื่อราคาพุ่งทะลุกรอบบน พร้อมตั้ง Stop-Loss และ Take-Profit อัตโนมัติเพื่อคุมความเสี่ยงอย่างเข้มงวด',
                best: 'สายเก็งกำไรระยะสั้นที่ต้องการจับจังหวะราคาพุ่งระเบิดจากกรอบสะสม',
                pros: 'โอกาสได้กำไรเร็วในจังหวะตลาดเบรกเอาท์แรงๆ พร้อมระบบตัดขาดทุนทันที',
                risks: 'อาจเจอสัญญาณเบรกหลอก (Fakeout) จึงควรใช้ขนาดไม้พอเหมาะและตั้ง SL เสมอ'
            },
            en: {
                name: 'Bollinger Volatility Breakout',
                badge: 'High Risk • Short-Term',
                how: 'Monitors Bollinger Band squeezes and triggers a fast entry when price breaks out above the upper volatility band, guarded tightly by Stop-Loss, Take-Profit, and Trailing Stop.',
                best: 'Active short-term traders targeting explosive volatility expansions.',
                pros: 'Captures rapid breakout rallies early with strict automated exit protection.',
                risks: 'False breakouts (fakeouts) happen; always keep position sizing disciplined.'
            },
            svg: function () {
                return `
                <svg viewBox="0 0 420 180" class="sg-svg" aria-label="Breakout Animation">
                    <!-- Bollinger Squeeze to Expansion -->
                    <path d="M25,75 C90,78 150,82 195,84 C245,76 300,45 395,28 L395,152 C300,136 245,112 195,104 C150,106 90,110 25,113 Z" fill="rgba(94,92,230,0.12)"/>
                    <path d="M25,75 C90,78 150,82 195,84 C245,76 300,45 395,28" fill="none" stroke="#5E5CE6" stroke-width="1.6" stroke-dasharray="4 3"/>
                    <path d="M25,113 C90,110 150,106 195,104 C245,112 300,136 395,152" fill="none" stroke="#5E5CE6" stroke-width="1.6" stroke-dasharray="4 3"/>
                    <path class="sg-draw-line" d="M25,95 L70,90 L115,97 L160,92 L205,94 L245,66 L295,46 L355,34" fill="none" stroke="#30D158" stroke-width="3.2" stroke-linecap="round"/>
                    <circle cx="242" cy="68" r="14" fill="rgba(48,209,88,0.22)" class="sg-pulse-ring"/>
                    <circle cx="242" cy="68" r="6" fill="#30D158"/>
                    <text x="242" y="102" class="sg-label-green" text-anchor="middle">BREAKOUT!</text>
                    <text x="115" y="68" class="sg-label" text-anchor="middle">SQUEEZE</text>
                </svg>`;
            }
        },
        {
            id: 'MOMENTUM',
            risk: 'HIGH',
            th: {
                name: 'Fast Momentum Scalping (สเกาล์ปปิ้งโมเมนตัม)',
                badge: 'ความเสี่ยงสูง • ระยะสั้นมาก',
                how: 'ผสาน EMA 9/21 และ RSI(7) ความเร็วสูงเพื่อตรวจจับแรงส่งระยะสั้น เข้าทำกำไรเร็วเมื่อโมเมนตัมเร่งตัว และใช้ Trailing Stop แคบๆ เพื่อล็อกกำไรทันทีที่แรงส่งแผ่วลง',
                best: 'เทรดเดอร์สายซิ่งที่ต้องการเข้า-ออกไวในเหรียญที่มีสภาพคล่องและวอลุ่มสูง',
                pros: 'ตอบสนองต่อแรงซื้อเร็วมาก ล็อกกำไรไวด้วย Trailing Stop',
                risks: 'ความผันผวนสูงและมีโอกาสเทรดถี่ ควรทดสอบในโหมด Paper Trade ก่อนใช้เงินจริง'
            },
            en: {
                name: 'Fast Momentum Scalping',
                badge: 'High Risk • Short-Term',
                how: 'Combines fast EMA(9/21) alignment with RSI(7) impulse detection to enter high-velocity bursts and lock in quick gains via tight Stop-Loss and Trailing Take-Profit.',
                best: 'High-frequency momentum traders on liquid, volatile pairs.',
                pros: 'Ultra-responsive to sudden surges with automated trailing profit protection.',
                risks: 'Higher trade frequency and volatility; test in Paper Mode before going live.'
            },
            svg: function () {
                return `
                <svg viewBox="0 0 420 180" class="sg-svg" aria-label="Momentum Animation">
                    <!-- Impulse Candles -->
                    <rect x="60" y="118" width="16" height="26" rx="4" fill="#64748b" opacity="0.6"/>
                    <rect x="96" y="112" width="16" height="30" rx="4" fill="#30D158" class="sg-candle" style="animation-delay:0.1s"/>
                    <rect x="132" y="96" width="16" height="38" rx="4" fill="#30D158" class="sg-candle" style="animation-delay:0.25s"/>
                    <rect x="168" y="76" width="16" height="44" rx="4" fill="#30D158" class="sg-candle" style="animation-delay:0.4s"/>
                    <rect x="204" y="54" width="16" height="48" rx="4" fill="#30D158" class="sg-candle" style="animation-delay:0.55s"/>
                    <rect x="240" y="42" width="16" height="36" rx="4" fill="#30D158" class="sg-candle" style="animation-delay:0.7s"/>
                    <rect x="276" y="56" width="16" height="28" rx="4" fill="#FF453A" class="sg-candle" style="animation-delay:0.9s"/>
                    <path class="sg-draw-line" d="M50,136 C110,130 165,104 220,68 C255,48 285,54 335,72" fill="none" stroke="#FF9F0A" stroke-width="3" stroke-linecap="round"/>
                    <text x="140" y="160" class="sg-label-green" text-anchor="middle">IMPULSE ENTRY</text>
                    <text x="295" y="42" class="sg-label-red" text-anchor="middle">TRAILING TP</text>
                </svg>`;
            }
        }
    ];

    let modalEl = null;
    let activeId = 'DCA';
    let applyCallback = null;

    function findStrategy(id) {
        const key = String(id || 'DCA').toUpperCase();
        return STRATEGIES.find((s) => s.id === key) || STRATEGIES[0];
    }

    function riskClass(risk) {
        if (risk === 'LOW') return 'ios-badge-low';
        if (risk === 'MEDIUM') return 'ios-badge-medium';
        return 'ios-badge-high';
    }

    function ensureModal() {
        if (modalEl) return modalEl;
        modalEl = document.createElement('div');
        modalEl.className = 'sg-backdrop';
        modalEl.id = 'strategy-guide-modal';
        modalEl.setAttribute('role', 'dialog');
        modalEl.setAttribute('aria-modal', 'true');
        modalEl.innerHTML = `
            <div class="sg-dialog ios-glass">
                <div class="sg-header">
                    <div>
                        <span class="sg-eyebrow" id="sg-modal-title">คู่มือการทำงานกลยุทธ์</span>
                        <h3 class="sg-title" id="sg-strat-title"></h3>
                    </div>
                    <button type="button" class="sg-close-btn" id="sg-close-x" aria-label="Close">
                        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line></svg>
                    </button>
                </div>
                <div class="sg-tabs" id="sg-tabs"></div>
                <div class="sg-body">
                    <div class="sg-stage" id="sg-stage"></div>
                    <div class="sg-badge-row" id="sg-badge-row"></div>
                    <div class="sg-info-grid" id="sg-info-grid"></div>
                </div>
                <div class="sg-footer">
                    <button type="button" class="ios-btn-secondary ios-btn-sm" id="sg-close-btn">ปิดหน้าต่าง</button>
                    <button type="button" class="ios-btn-primary ios-btn-sm" id="sg-apply-btn">ใช้การตั้งค่าแนะนำ</button>
                </div>
            </div>
        `;
        document.body.appendChild(modalEl);

        modalEl.addEventListener('click', (e) => {
            if (e.target === modalEl) close();
        });
        modalEl.querySelector('#sg-close-x').addEventListener('click', close);
        modalEl.querySelector('#sg-close-btn').addEventListener('click', close);
        modalEl.querySelector('#sg-apply-btn').addEventListener('click', () => {
            const cb = applyCallback;
            const current = activeId;
            close();
            if (typeof cb === 'function') {
                cb(current);
            }
        });

        document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape' && modalEl.classList.contains('open')) {
                close();
            }
        });

        window.addEventListener('langchange', () => {
            if (modalEl && modalEl.classList.contains('open')) {
                render();
            }
        });

        return modalEl;
    }

    function render() {
        const el = ensureModal();
        const lang = window.I18N ? window.I18N.getLang() : 'th';
        const tr = (k, fb) => (window.I18N ? window.I18N.t(k, fb) : fb);
        const strat = findStrategy(activeId);
        const copy = strat[lang] || strat.th;

        el.querySelector('#sg-modal-title').textContent = tr('guide.modal_title', 'คู่มือการทำงานกลยุทธ์');
        el.querySelector('#sg-strat-title').textContent = copy.name;
        el.querySelector('#sg-close-btn').textContent = tr('guide.close', 'ปิดหน้าต่าง');

        const applyBtn = el.querySelector('#sg-apply-btn');
        applyBtn.textContent = tr('guide.apply_btn', 'ใช้การตั้งค่าแนะนำ');
        applyBtn.style.display = typeof applyCallback === 'function' ? 'inline-flex' : 'none';

        // Tabs
        const tabs = el.querySelector('#sg-tabs');
        tabs.innerHTML = '';
        STRATEGIES.forEach((s) => {
            const btn = document.createElement('button');
            btn.type = 'button';
            btn.className = 'sg-tab' + (s.id === strat.id ? ' active' : '');
            btn.textContent = s.id === 'VALUE_AVG' ? 'VALUE AVG' : s.id.replace('_', ' ');
            btn.addEventListener('click', () => {
                activeId = s.id;
                render();
            });
            tabs.appendChild(btn);
        });

        // Animated SVG Stage
        el.querySelector('#sg-stage').innerHTML = strat.svg();

        // Risk Badge
        el.querySelector('#sg-badge-row').innerHTML =
            '<span class="' + riskClass(strat.risk) + '">' + copy.badge + '</span>';

        // Info Grid
        el.querySelector('#sg-info-grid').innerHTML = `
            <div class="sg-info-box sg-info-full">
                <h6>${tr('guide.how_it_works', 'หลักการทำงาน')}</h6>
                <p>${copy.how}</p>
            </div>
            <div class="sg-info-box sg-info-full">
                <h6>${tr('guide.best_for', 'เหมาะกับใคร')}</h6>
                <p>${copy.best}</p>
            </div>
            <div class="sg-info-box sg-info-pro">
                <h6>${tr('guide.pros', 'จุดเด่น')}</h6>
                <p>${copy.pros}</p>
            </div>
            <div class="sg-info-box sg-info-risk">
                <h6>${tr('guide.risks', 'ความเสี่ยง')}</h6>
                <p>${copy.risks}</p>
            </div>
        `;
    }

    function open(strategyType, onApplyPreset) {
        activeId = findStrategy(strategyType).id;
        applyCallback = typeof onApplyPreset === 'function' ? onApplyPreset : null;
        const el = ensureModal();
        render();
        el.classList.add('open');
        document.body.style.overflow = 'hidden';
    }

    function close() {
        if (!modalEl) return;
        modalEl.classList.remove('open');
        document.body.style.overflow = '';
    }

    window.StrategyGuide = {
        open,
        close,
        strategies: STRATEGIES
    };
})();
