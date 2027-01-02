/* ==========================================================================
   Stupid Bot — Production Backtest, Forward Test & 9-Strategy Compare Lab
   APIs:
     window.BacktestModal.openForBot(strategyId, symbol, strategyType, defaultTab)
     window.BacktestModal.openForConfig(configObj)
   ========================================================================== */
(function () {
  'use strict';

  var modalEl = null;
  var eqChart = null;
  var priceChart = null;
  var compareChart = null;
  var autoRefreshTimer = null;
  var reqSeq = 0;
  var ftInFlight = false;

  var currentCtx = {
    strategyId: null,
    config: null,
    symbol: 'BTC_THB',
    strategyType: 'DCA',
    tab: 'backtest',
    lookbackDays: 30,
    initialCapital: 100000,
    feePct: 0.25,
    slOverride: '',
    tpOverride: '',
    lastBacktest: null,
    lastForward: null,
    lastCompare: null,
  };

  function isTH() {
    return !window.I18N || window.I18N.getLang() !== 'en';
  }

  function getCsrfToken() {
    var meta = document.querySelector('meta[name="csrf-token"]');
    if (meta && meta.content) return meta.content;
    var inp = document.querySelector('input[name="csrf_token"]');
    return inp ? inp.value : '';
  }

  function parsePair(symbol) {
    var s = String(symbol || 'BTC_THB').trim().toUpperCase();
    if (s.indexOf('THB_') === 0) {
      var b1 = s.slice(4) || 'BTC';
      return { base: b1, display: b1 + '/THB' };
    }
    if (s.slice(-4) === '_THB') {
      var b2 = s.slice(0, -4) || 'BTC';
      return { base: b2, display: b2 + '/THB' };
    }
    var parts = s.split('_');
    return { base: parts[0] || 'BTC', display: parts.length > 1 ? parts[0] + '/' + parts[1] : s };
  }

  function parseJsonResp(r) {
    return r.json().catch(function () {
      return { ok: false, error: 'HTTP ' + r.status };
    }).then(function (data) {
      if (!r.ok && (!data || data.ok !== false)) {
        return Object.assign({ ok: false, error: (data && data.error) || ('HTTP ' + r.status) }, data || {});
      }
      return data;
    });
  }

  function parseFeePct() {
    var raw = parseFloat(document.getElementById('btFeeInput').value);
    return Number.isFinite(raw) ? Math.max(0, raw) : 0.25;
  }

  function fmtTHB(n) {
    var raw = Number(n);
    var num = Number.isFinite(raw) ? raw : 0;
    if (Math.abs(num) < 0.005) num = 0;
    return (num < 0 ? '-฿' : '฿') + Math.abs(num).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }

  function fmtSignedTHB(n) {
    var raw = Number(n);
    var num = Number.isFinite(raw) ? raw : 0;
    if (Math.abs(num) < 0.005) return '฿0.00';
    if (num > 0) return '+฿' + num.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    return '-฿' + Math.abs(num).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }

  function fmtPct(n) {
    var raw = Number(n);
    var num = Number.isFinite(raw) ? raw : 0;
    if (Math.abs(num) < 0.005) return '0.00%';
    return (num > 0 ? '+' : '') + num.toFixed(2) + '%';
  }

  function escHtml(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function stopAutoRefresh() {
    if (autoRefreshTimer) {
      clearInterval(autoRefreshTimer);
      autoRefreshTimer = null;
    }
    var cb = document.getElementById('ftAutoRefreshToggle');
    if (cb) cb.checked = false;
  }

  function ensureModal() {
    if (modalEl) return modalEl;

    var wrapper = document.createElement('div');
    wrapper.innerHTML = [
      '<div class="modal fade" id="btLabModal" tabindex="-1" aria-hidden="true">',
      '  <div class="modal-dialog modal-dialog-centered modal-xl modal-dialog-scrollable">',
      '    <div class="modal-content bt-lab-content border-0">',
      '      <!-- Header -->',
      '      <div class="bt-lab-header">',
      '        <div class="d-flex align-items-center gap-2 min-w-0">',
      '          <div class="coin-badge flex-shrink-0" id="btCoinBadge" style="background: linear-gradient(135deg,#163A66,#1F5FA8); width:38px; height:38px; font-size:0.75rem;">BTC</div>',
      '          <div class="min-w-0">',
      '            <div class="d-flex align-items-center gap-2 flex-wrap">',
      '              <h5 class="modal-title fw-bold mb-0 text-truncate" id="btTitle" style="font-size:1.05rem;">Strategy Lab</h5>',
      '              <span class="ios-pill bg-primary-subtle text-primary fw-bold" style="font-size:0.68rem;" id="btBadgeType">DCA</span>',
      '            </div>',
      '            <div class="text-secondary text-truncate" style="font-size:0.74rem;" id="btSubtitle"></div>',
      '          </div>',
      '        </div>',
      '        <div class="d-flex align-items-center gap-2 ms-auto flex-wrap">',
      '          <div class="bt-lab-tabs" id="btTabSwitch">',
      '            <button type="button" class="active" data-bt-tab="backtest"><i class="fas fa-clock-rotate-left me-1"></i><span id="btTabLblBacktest">Backtest ย้อนหลัง</span></button>',
      '            <button type="button" data-bt-tab="forward"><i class="fas fa-wave-square me-1"></i><span id="btTabLblForward">Forward สด</span></button>',
      '            <button type="button" data-bt-tab="compare"><i class="fas fa-ranking-star me-1"></i><span id="btTabLblCompare">เทียบ 9 กลยุทธ์</span></button>',
      '          </div>',
      '          <button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button>',
      '        </div>',
      '      </div>',
      '',
      '      <div class="modal-body px-3 px-md-4 pb-4 pt-3">',
      '        <!-- Backtest / Compare Toolbar -->',
      '        <div id="btControlsBar" class="bt-lab-toolbar">',
      '          <div class="d-flex align-items-center gap-1 flex-wrap" id="btPeriodGroup">',
      '            <button type="button" class="bt-period-pill" data-days="7">7D</button>',
      '            <button type="button" class="bt-period-pill active" data-days="30">30D</button>',
      '            <button type="button" class="bt-period-pill" data-days="90">90D</button>',
      '            <button type="button" class="bt-period-pill" data-days="180">180D</button>',
      '            <button type="button" class="bt-period-pill" data-days="365">1Y</button>',
      '            <button type="button" class="bt-period-pill" data-days="730">2Y</button>',
      '            <button type="button" class="bt-period-pill" data-days="1095">3Y</button>',
      '            <button type="button" class="bt-period-pill" data-days="1825">5Y</button>',
      '          </div>',
      '          <div class="d-flex align-items-center gap-2 flex-wrap">',
      '            <label class="bt-param-chip mb-0"><span class="text-secondary">฿</span><input type="number" id="btCapitalInput" value="100000" min="1000" step="5000" style="width:76px;"></label>',
      '            <label class="bt-param-chip mb-0"><span class="text-secondary">Fee%</span><input type="number" id="btFeeInput" value="0.25" min="0" max="5" step="0.05" style="width:44px;"></label>',
      '            <label class="bt-param-chip mb-0 bt-single-only"><span class="text-danger">SL%</span><input type="number" id="btSlInput" placeholder="-" min="0" max="80" step="0.5" style="width:40px;"></label>',
      '            <label class="bt-param-chip mb-0 bt-single-only"><span class="text-success">TP%</span><input type="number" id="btTpInput" placeholder="-" min="0" max="500" step="1" style="width:42px;"></label>',
      '            <button type="button" class="ios-btn-primary ios-btn-sm px-3 fw-semibold" id="btRunBtn">',
      '              <i class="fas fa-play me-1"></i><span id="btRunBtnTxt">รันทดสอบ</span>',
      '            </button>',
      '          </div>',
      '        </div>',
      '',
      '        <!-- Forward Test Live Panel -->',
      '        <div id="ftControlsBar" class="ai-glow-card p-3 rounded-4 mb-3 d-none">',
      '          <div class="d-flex flex-wrap justify-content-between align-items-center gap-3">',
      '            <div>',
      '              <div class="d-flex align-items-center gap-2 flex-wrap mb-1">',
      '                <span class="ios-pill bg-success-subtle text-success fw-bold d-inline-flex align-items-center gap-1" style="font-size:0.68rem;"><span class="bt-live-dot"></span>LIVE BITKUB</span>',
      '                <span class="fw-bold tabular-nums fs-6" id="ftLivePrice">฿0.00</span>',
      '                <span class="ios-pill fw-bold" id="ftSignalBadge" style="font-size:0.72rem;">HOLD</span>',
      '              </div>',
      '              <div class="small fw-medium" id="ftSignalReason">-</div>',
      '              <div class="text-secondary tabular-nums mt-1" style="font-size:0.73rem;" id="ftIndicators"></div>',
      '            </div>',
      '            <div class="d-flex align-items-center gap-2 flex-wrap">',
      '              <label class="d-inline-flex align-items-center gap-1 small text-secondary mb-0" style="cursor:pointer;">',
      '                <input type="checkbox" class="ios-toggle" id="ftAutoRefreshToggle" style="transform:scale(0.8);">',
      '                <span style="font-size:0.74rem;" id="ftAutoLbl">สด 15วิ</span>',
      '              </label>',
      '              <button type="button" class="ios-btn-secondary ios-btn-sm px-2 px-md-3" id="ftRefreshBtn">',
      '                <i class="fas fa-rotate me-1"></i><span id="ftRefreshTxt">รีเฟรช</span>',
      '              </button>',
      '              <button type="button" class="ios-btn-primary ios-btn-sm px-2 px-md-3" id="ftTickBtn" title="รันสัญญาณสดเดี๋ยวนี้ด้วยกระเป๋าจำลอง">',
      '                <i class="fas fa-bolt me-1"></i><span id="ftTickTxt">รันสัญญาณสดตอนนี้</span>',
      '              </button>',
      '              <button type="button" class="ios-btn-secondary ios-btn-sm px-2 px-md-3 d-none" id="ftStartPaperBtn">',
      '                <i class="fas fa-flask text-primary me-1"></i><span id="ftStartPaperTxt">เปิดโหมดจำลองอัตโนมัติ</span>',
      '              </button>',
      '            </div>',
      '          </div>',
      '        </div>',
      '',
      '        <!-- Loading & Error -->',
      '        <div id="btLoading" class="text-center py-5 d-none">',
      '          <div class="spinner-border text-primary mb-2" role="status"></div>',
      '          <div class="small text-secondary" id="btLoadingText">กำลังดึงข้อมูลราคาจริงจาก Bitkub...</div>',
      '        </div>',
      '        <div id="btError" class="alert alert-danger rounded-4 d-none mb-3 small"></div>',
      '',
      '        <!-- Single Strategy Results (Backtest & Forward) -->',
      '        <div id="btResults" class="d-none">',
      '          <!-- Hero Verdict Card -->',
      '          <div id="btVerdictBanner" class="bt-hero-verdict">',
      '            <div>',
      '              <div class="d-flex align-items-center gap-2 flex-wrap mb-1">',
      '                <span class="fw-bold fs-4 tabular-nums" id="btHeroPnl">+฿0.00</span>',
      '                <span class="ios-pill fw-bold tabular-nums" id="btHeroPct" style="font-size:0.78rem;">+0.00%</span>',
      '                <span class="ios-pill bg-body-secondary text-secondary fw-semibold" id="btVerdictBadge" style="font-size:0.7rem;"></span>',
      '              </div>',
      '              <div class="small" id="btVerdictSummary"></div>',
      '            </div>',
      '            <div class="text-md-end">',
      '              <div class="small fw-semibold tabular-nums" id="btDeployedInfo"></div>',
      '              <div class="text-secondary" style="font-size:0.72rem;" id="btNoteText"></div>',
      '            </div>',
      '          </div>',
      '',
      '          <!-- 6 Decision KPIs -->',
      '          <div class="bt-kpi-grid" id="btKpiRow"></div>',
      '',
      '          <!-- 2 Modern Charts -->',
      '          <div class="row g-3 mb-3">',
      '            <div class="col-12 col-lg-7">',
      '              <div class="ios-card p-3 h-100">',
      '                <div class="d-flex justify-content-between align-items-center mb-2 gap-2">',
      '                  <div class="fw-bold small" id="btEqTitle">มูลค่าพอร์ต vs Buy &amp; Hold (THB)</div>',
      '                  <span class="ios-pill bg-body-secondary text-secondary tabular-nums" style="font-size:0.7rem;" id="btEqFinal"></span>',
      '                </div>',
      '                <div class="bt-chart-box"><canvas id="btEquityCanvas"></canvas></div>',
      '              </div>',
      '            </div>',
      '            <div class="col-12 col-lg-5">',
      '              <div class="ios-card p-3 h-100">',
      '                <div class="d-flex justify-content-between align-items-center mb-2 gap-2">',
      '                  <div class="fw-bold small" id="btPriceTitle">ราคาจริง &amp; จุดเข้าซื้อ/ขาย</div>',
      '                  <span class="ios-pill bg-body-secondary text-secondary tabular-nums" style="font-size:0.7rem;" id="btCandleInfo"></span>',
      '                </div>',
      '                <div class="bt-chart-box"><canvas id="btPriceCanvas"></canvas></div>',
      '              </div>',
      '            </div>',
      '          </div>',
      '',
      '          <!-- Trade Log -->',
      '          <div class="ios-card p-3">',
      '            <div class="d-flex justify-content-between align-items-center mb-2">',
      '              <div class="fw-bold small"><i class="fas fa-list-ul text-primary me-1"></i><span id="btTradesTitle">ประวัติออเดอร์ที่จำลองได้</span></div>',
      '              <span class="ios-pill bg-body-secondary text-secondary" style="font-size:0.7rem;" id="btTradesCount">0</span>',
      '            </div>',
      '            <div class="table-responsive" style="max-height:220px; overflow-y:auto;">',
      '              <table class="table table-sm table-hover align-middle mb-0 ios-table">',
      '                <thead>',
      '                  <tr class="small text-secondary">',
      '                    <th>เวลา</th>',
      '                    <th>ฝั่ง</th>',
      '                    <th class="text-end">ราคา</th>',
      '                    <th class="text-end">มูลค่า (฿)</th>',
      '                    <th class="text-end">กำไร/ขาดทุน</th>',
      '                    <th>เหตุผล</th>',
      '                  </tr>',
      '                </thead>',
      '                <tbody id="btTradesBody"></tbody>',
      '              </table>',
      '            </div>',
      '          </div>',
      '        </div>',
      '',
      '        <!-- Compare All 9 Strategies Results -->',
      '        <div id="btCompareResults" class="d-none">',
      '          <div class="ios-card p-3 mb-3">',
      '            <div class="d-flex flex-wrap justify-content-between align-items-center gap-2 mb-2">',
      '              <div class="fw-bold small"><i class="fas fa-trophy text-warning me-1"></i><span id="btCmpTitle">เปรียบเทียบผลตอบแทนทั้ง 9 กลยุทธ์บนเหรียญเดียวกัน</span></div>',
      '              <span class="ios-pill bg-primary-subtle text-primary tabular-nums" style="font-size:0.72rem;" id="btCmpBhBadge">Buy &amp; Hold: 0%</span>',
      '            </div>',
      '            <div style="height:250px; position:relative;"><canvas id="btCompareCanvas"></canvas></div>',
      '          </div>',
      '          <div class="ios-card p-3">',
      '            <div class="table-responsive">',
      '              <table class="table table-sm table-hover align-middle mb-0 ios-table">',
      '                <thead>',
      '                  <tr class="small text-secondary">',
      '                    <th>#</th>',
      '                    <th>กลยุทธ์</th>',
      '                    <th>ความเสี่ยง</th>',
      '                    <th class="text-end">กำไร/ขาดทุน</th>',
      '                    <th class="text-end">Alpha</th>',
      '                    <th class="text-end">Max DD</th>',
      '                    <th class="text-end">Win%</th>',
      '                    <th class="text-end">เทรด</th>',
      '                    <th class="text-end"></th>',
      '                  </tr>',
      '                </thead>',
      '                <tbody id="btCompareBody"></tbody>',
      '              </table>',
      '            </div>',
      '          </div>',
      '        </div>',
      '      </div>',
      '    </div>',
      '  </div>',
      '</div>',
    ].join('\n');

    document.body.appendChild(wrapper.firstElementChild);
    modalEl = document.getElementById('btLabModal');

    modalEl.addEventListener('hidden.bs.modal', stopAutoRefresh);
    modalEl.addEventListener('shown.bs.modal', function () {
      setTimeout(function () {
        if (eqChart) eqChart.resize();
        if (priceChart) priceChart.resize();
        if (compareChart) compareChart.resize();
      }, 60);
    });

    // Tab switching
    modalEl.querySelectorAll('[data-bt-tab]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        var tab = btn.getAttribute('data-bt-tab');
        if (tab === 'forward' && !currentCtx.strategyId) {
          if (window.IOSUI && window.IOSUI.toast) {
            window.IOSUI.toast(
              isTH() ? 'กรุณาบันทึกบอทก่อนเพื่อติดตาม Forward Test สด' : 'Save this bot first to track Live Forward Test.',
              'warning'
            );
          }
          return;
        }
        if (tab !== 'forward') stopAutoRefresh();
        setActiveTab(tab);
        if (tab === 'backtest') {
          if (currentCtx.lastBacktest) renderReport(currentCtx.lastBacktest);
          else runBacktest();
        } else if (tab === 'forward') {
          runForwardTest();
        } else {
          runCompareAll();
        }
      });
    });

    // Period pills
    modalEl.querySelectorAll('.bt-period-pill').forEach(function (btn) {
      btn.addEventListener('click', function () {
        modalEl.querySelectorAll('.bt-period-pill').forEach(function (b) { b.classList.remove('active'); });
        btn.classList.add('active');
        currentCtx.lookbackDays = parseInt(btn.getAttribute('data-days'), 10) || 30;
        if (currentCtx.tab === 'compare') runCompareAll();
        else runBacktest();
      });
    });

    document.getElementById('btRunBtn').addEventListener('click', function () {
      if (currentCtx.tab === 'compare') runCompareAll();
      else runBacktest();
    });

    document.getElementById('ftRefreshBtn').addEventListener('click', function () {
      runForwardTest();
    });

    document.getElementById('ftTickBtn').addEventListener('click', function () {
      runForwardTick();
    });

    document.getElementById('ftStartPaperBtn').addEventListener('click', function () {
      startForwardPaper();
    });

    document.getElementById('ftAutoRefreshToggle').addEventListener('change', function (e) {
      if (e.target.checked) {
        if (autoRefreshTimer) clearInterval(autoRefreshTimer);
        autoRefreshTimer = setInterval(function () {
          if (!document.hidden && !ftInFlight && currentCtx.tab === 'forward' && currentCtx.strategyId) {
            runForwardTest(true);
          }
        }, 15000);
      } else {
        stopAutoRefresh();
      }
    });

    return modalEl;
  }

  function setActiveTab(tab) {
    currentCtx.tab = tab;
    modalEl.querySelectorAll('[data-bt-tab]').forEach(function (b) {
      b.classList.toggle('active', b.getAttribute('data-bt-tab') === tab);
    });
    document.getElementById('btControlsBar').classList.toggle('d-none', tab === 'forward');
    document.getElementById('ftControlsBar').classList.toggle('d-none', tab !== 'forward');
    modalEl.querySelectorAll('.bt-single-only').forEach(function (el) {
      el.classList.toggle('d-none', tab === 'compare');
    });
    if (tab === 'compare') {
      document.getElementById('btResults').classList.add('d-none');
    } else {
      document.getElementById('btCompareResults').classList.add('d-none');
    }
  }

  function setLoading(show, msg) {
    document.getElementById('btLoading').classList.toggle('d-none', !show);
    if (msg) document.getElementById('btLoadingText').textContent = msg;
    if (show) {
      document.getElementById('btError').classList.add('d-none');
      document.getElementById('btResults').classList.add('d-none');
      document.getElementById('btCompareResults').classList.add('d-none');
    }
  }

  function showError(msg) {
    setLoading(false);
    var errEl = document.getElementById('btError');
    errEl.textContent = msg;
    errEl.classList.remove('d-none');
  }

  function runBacktest() {
    var seq = ++reqSeq;
    currentCtx.initialCapital = Math.max(1000, parseFloat(document.getElementById('btCapitalInput').value) || 100000);
    currentCtx.feePct = parseFeePct();
    var slVal = document.getElementById('btSlInput').value;
    var tpVal = document.getElementById('btTpInput').value;

    setLoading(true, isTH()
      ? 'กำลังดึงกราฟย้อนหลังจริงจาก Bitkub (' + currentCtx.lookbackDays + ' วัน)...'
      : 'Fetching real Bitkub historical candles (' + currentCtx.lookbackDays + 'd)...');

    var body = Object.assign({}, currentCtx.config || {}, {
      lookback_days: currentCtx.lookbackDays,
      initial_capital: currentCtx.initialCapital,
      fee_pct: currentCtx.feePct,
    });
    if (currentCtx.strategyId) body.strategy_id = currentCtx.strategyId;
    if (slVal !== '') body.stop_loss_pct = parseFloat(slVal);
    if (tpVal !== '') body.take_profit_pct = parseFloat(tpVal);

    fetch('/api/backtest/run', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': getCsrfToken() },
      body: JSON.stringify(body),
    })
      .then(parseJsonResp)
      .then(function (data) {
        if (seq !== reqSeq) return;
        if (!data || !data.ok) {
          showError((data && data.error) || 'Backtest failed.');
          return;
        }
        currentCtx.lastBacktest = data;
        renderReport(data);
      })
      .catch(function (err) {
        if (seq === reqSeq) showError('Network error: ' + err.message);
      });
  }

  function runForwardTest(silent) {
    if (!currentCtx.strategyId) return;
    if (silent && ftInFlight) return;
    var seq = ++reqSeq;
    ftInFlight = true;
    if (!silent) {
      setLoading(true, isTH()
        ? 'กำลังดึงราคาตลาดสด Bitkub และคำนวณผล Forward Test...'
        : 'Fetching live Bitkub market data & Forward Test...');
    }

    fetch('/api/forward-test/' + currentCtx.strategyId + '?days=14', {
      method: 'GET',
      headers: { 'Accept': 'application/json' },
    })
      .then(parseJsonResp)
      .then(function (data) {
        ftInFlight = false;
        if (seq !== reqSeq) return;
        if (!data || !data.ok) {
          if (!silent) showError((data && data.error) || 'Forward Test failed.');
          return;
        }
        currentCtx.lastForward = data;
        renderForwardBar(data);
        renderReport(data);
      })
      .catch(function (err) {
        ftInFlight = false;
        if (seq === reqSeq && !silent) showError('Network error: ' + err.message);
      });
  }

  function runForwardTick() {
    if (!currentCtx.strategyId) return;
    var btn = document.getElementById('ftTickBtn');
    btn.disabled = true;
    fetch('/api/forward-test/' + currentCtx.strategyId + '/tick', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': getCsrfToken() },
      body: JSON.stringify({}),
    })
      .then(parseJsonResp)
      .then(function (data) {
        btn.disabled = false;
        if (data && data.ok) {
          var msg = isTH() ? data.message_th : data.message_en;
          if (window.IOSUI && window.IOSUI.toast) {
            window.IOSUI.toast(msg || 'Tick evaluated', data.executed ? 'success' : 'info');
          }
          runForwardTest();
        } else {
          showError((data && data.error) || 'Forward tick failed.');
        }
      })
      .catch(function (err) {
        btn.disabled = false;
        showError(err.message);
      });
  }

  function startForwardPaper() {
    if (!currentCtx.strategyId) return;
    var btn = document.getElementById('ftStartPaperBtn');
    btn.disabled = true;
    fetch('/api/forward-test/' + currentCtx.strategyId + '/start', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': getCsrfToken() },
      body: JSON.stringify({}),
    })
      .then(parseJsonResp)
      .then(function (data) {
        btn.disabled = false;
        if (data && data.ok) {
          if (window.IOSUI && window.IOSUI.toast) {
            window.IOSUI.toast(data.message || 'Forward Test started!', 'success');
          }
          runForwardTest();
        } else {
          showError((data && data.error) || 'Failed to start Forward Test.');
        }
      })
      .catch(function (err) {
        btn.disabled = false;
        showError(err.message);
      });
  }

  function runCompareAll() {
    var seq = ++reqSeq;
    currentCtx.initialCapital = Math.max(1000, parseFloat(document.getElementById('btCapitalInput').value) || 100000);
    currentCtx.feePct = parseFeePct();

    setLoading(true, isTH()
      ? 'กำลังเปรียบเทียบทั้ง 9 กลยุทธ์บน ' + currentCtx.symbol + ' (' + currentCtx.lookbackDays + ' วัน)...'
      : 'Comparing all 9 strategies on ' + currentCtx.symbol + ' (' + currentCtx.lookbackDays + 'd)...');

    fetch('/api/backtest/compare', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': getCsrfToken() },
      body: JSON.stringify({
        symbol: currentCtx.symbol,
        lookback_days: currentCtx.lookbackDays,
        initial_capital: currentCtx.initialCapital,
        fee_pct: currentCtx.feePct,
      }),
    })
      .then(parseJsonResp)
      .then(function (data) {
        if (seq !== reqSeq) return;
        if (!data || !data.ok) {
          showError((data && data.error) || 'Comparison failed.');
          return;
        }
        currentCtx.lastCompare = data;
        renderCompareResults(data);
      })
      .catch(function (err) {
        if (seq === reqSeq) showError('Network error: ' + err.message);
      });
  }

  function renderForwardBar(data) {
    var sig = data.live_signal || {};
    document.getElementById('ftLivePrice').textContent = parsePair(data.symbol).display + ' ' + fmtTHB(data.live_price);
    var badge = document.getElementById('ftSignalBadge');
    var act = (sig.action || 'HOLD').toUpperCase();
    badge.textContent = (isTH() ? 'สัญญาณตอนนี้: ' : 'Signal: ') + act;
    badge.className = 'ios-pill fw-bold ' + (
      act === 'BUY' ? 'ios-badge-low' : (act === 'SELL' ? 'ios-badge-high' : 'bg-secondary-subtle text-secondary')
    );
    document.getElementById('ftSignalReason').textContent = sig.reason || '-';

    var indParts = [];
    if (sig.rsi_14 != null) indParts.push('RSI(14): ' + sig.rsi_14);
    if (sig.ema_20 != null) indParts.push('EMA20: ฿' + Number(sig.ema_20).toLocaleString());
    if (sig.ema_50 != null) indParts.push('EMA50: ฿' + Number(sig.ema_50).toLocaleString());
    if (sig.checked_at) indParts.push((isTH() ? 'อัปเดต ' : 'Updated ') + sig.checked_at);
    document.getElementById('ftIndicators').textContent = indParts.join('  •  ');

    var startBtn = document.getElementById('ftStartPaperBtn');
    startBtn.classList.toggle('d-none', Boolean(data.is_active && data.paper_mode));
  }

  function renderReport(data) {
    setLoading(false);
    document.getElementById('btError').classList.add('d-none');
    document.getElementById('btCompareResults').classList.add('d-none');
    document.getElementById('btResults').classList.remove('d-none');

    var th = isTH();
    var m = data.metrics || {};
    var v = m.verdict || {};

    // Hero Verdict Card
    var banner = document.getElementById('btVerdictBanner');
    var code = v.code || 'MODERATE';
    var styleMap = {
      STRONG: 'background: linear-gradient(135deg, rgba(52,199,89,0.16), rgba(48,209,88,0.06)); border: 1px solid rgba(52,199,89,0.35);',
      GOOD: 'background: linear-gradient(135deg, rgba(0,122,255,0.14), rgba(90,200,250,0.06)); border: 1px solid rgba(0,122,255,0.32);',
      MODERATE: 'background: linear-gradient(135deg, rgba(255,149,0,0.14), rgba(255,204,0,0.05)); border: 1px solid rgba(255,149,0,0.32);',
      CAUTION: 'background: linear-gradient(135deg, rgba(255,59,48,0.14), rgba(255,105,97,0.05)); border: 1px solid rgba(255,59,48,0.32);',
    };
    banner.setAttribute('style', styleMap[code] || styleMap.MODERATE);

    var pnlColor = m.net_profit_thb > 0 ? 'var(--ios-green)' : (m.net_profit_thb < 0 ? 'var(--ios-red)' : 'var(--ios-text)');
    var heroPnl = document.getElementById('btHeroPnl');
    heroPnl.textContent = fmtSignedTHB(m.net_profit_thb);
    heroPnl.style.color = pnlColor;

    var heroPct = document.getElementById('btHeroPct');
    heroPct.textContent = fmtPct(m.net_profit_pct);
    heroPct.className = 'ios-pill fw-bold tabular-nums ' + (m.net_profit_pct >= 0 ? 'ios-badge-low' : 'ios-badge-high');

    document.getElementById('btVerdictBadge').textContent = th ? (v.label_th || '') : (v.label_en || '');
    document.getElementById('btVerdictSummary').textContent = th ? (v.summary_th || '') : (v.summary_en || '');
    document.getElementById('btNoteText').textContent = th ? (data.note_th || '') : (data.note_en || '');
    document.getElementById('btDeployedInfo').textContent = m.deployed_capital != null
      ? ((th ? 'ทุนที่ใช้หมุนเวียน: ' : 'Deployed: ') + fmtTHB(m.deployed_capital) + ' (' + (m.deployed_pct != null ? m.deployed_pct : 0) + '%)')
      : '';

    // 6 KPI Cards
    var alphaCls = m.alpha_pct > 0 ? 'text-success' : (m.alpha_pct < 0 ? 'text-danger' : 'text-secondary');
    var kpis = [
      { label: th ? 'พอร์ตสุดท้าย' : 'Final Equity', val: fmtTHB(m.final_equity), sub: (th ? 'ทุน ' : 'Init ') + fmtTHB(m.initial_capital), cls: '' },
      { label: th ? 'เทียบ Buy & Hold' : 'vs Buy & Hold', val: fmtPct(m.alpha_pct), sub: 'B&H ' + fmtPct(m.buy_hold_pct), cls: alphaCls },
      { label: 'Win Rate', val: Number(m.win_rate_pct || 0).toFixed(1) + '%', sub: 'PF ' + Number(m.profit_factor || 0).toFixed(2), cls: 'text-primary' },
      { label: 'Max Drawdown', val: '-' + Number(m.max_drawdown_pct || 0).toFixed(1) + '%', sub: th ? 'ย่อตัวสูงสุด' : 'Peak-to-Trough', cls: Number(m.max_drawdown_pct) > 15 ? 'text-danger' : 'text-warning' },
      { label: 'Sharpe Ratio', val: Number(m.sharpe_ratio || 0).toFixed(2), sub: th ? 'ผลตอบแทน/เสี่ยง' : 'Risk-Adjusted', cls: Number(m.sharpe_ratio) >= 1 ? 'text-success' : 'text-secondary' },
      { label: th ? 'จำนวนออเดอร์' : 'Trades', val: String(m.total_trades || 0), sub: 'B ' + (m.buy_count || 0) + ' • S ' + (m.sell_count || 0), cls: '' },
    ];

    document.getElementById('btKpiRow').innerHTML = kpis.map(function (k) {
      return [
        '<div class="bt-kpi-tile">',
        '  <div class="bt-k-label">' + escHtml(k.label) + '</div>',
        '  <div class="bt-k-val tabular-nums ' + k.cls + '">' + escHtml(k.val) + '</div>',
        '  <div class="bt-k-sub tabular-nums">' + escHtml(k.sub) + '</div>',
        '</div>',
      ].join('');
    }).join('');

    document.getElementById('btEqFinal').textContent = fmtTHB(m.final_equity);
    document.getElementById('btCandleInfo').textContent = parsePair(data.symbol).display + (data.candle_count ? ' • ' + data.candle_count + ' bars' : '');

    renderCharts(data);

    // Trade Log
    var trades = data.trades || [];
    document.getElementById('btTradesCount').textContent = trades.length + (th ? ' รายการ' : ' trades');
    var tbody = document.getElementById('btTradesBody');
    if (!trades.length) {
      tbody.innerHTML = '<tr><td colspan="6" class="text-center text-secondary py-4 small">' +
        (th ? 'ยังไม่มีรายการซื้อขายในช่วงเวลานี้ — ลองกด "รันสัญญาณสดตอนนี้" หรือเปลี่ยนช่วงเวลา' : 'No trades in this window.') + '</td></tr>';
    } else {
      tbody.innerHTML = trades.map(function (tr) {
        var sideBadge = tr.side === 'BUY'
          ? '<span class="ios-pill ios-badge-low" style="font-size:0.64rem;">BUY</span>'
          : '<span class="ios-pill ios-badge-high" style="font-size:0.64rem;">SELL</span>';
        var pnlTxt = tr.side === 'SELL'
          ? '<span class="tabular-nums fw-semibold ' + (tr.pnl_thb > 0 ? 'text-success' : (tr.pnl_thb < 0 ? 'text-danger' : 'text-secondary')) + '">' + fmtSignedTHB(tr.pnl_thb) + '</span>'
          : '<span class="text-secondary">-</span>';
        return [
          '<tr class="small">',
          '  <td class="text-secondary tabular-nums text-nowrap">' + escHtml(tr.time) + '</td>',
          '  <td>' + sideBadge + '</td>',
          '  <td class="text-end tabular-nums">฿' + Number(tr.price || 0).toLocaleString('en-US', { maximumFractionDigits: 2 }) + '</td>',
          '  <td class="text-end tabular-nums">฿' + Number(tr.cost_thb || 0).toLocaleString('en-US', { maximumFractionDigits: 2 }) + '</td>',
          '  <td class="text-end">' + pnlTxt + '</td>',
          '  <td class="text-secondary" style="max-width:210px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;" title="' + escHtml(tr.reason) + '">' + escHtml(tr.reason) + '</td>',
          '</tr>',
        ].join('');
      }).join('');
    }
  }

  function renderCompareResults(data) {
    setLoading(false);
    document.getElementById('btResults').classList.add('d-none');
    document.getElementById('btCompareResults').classList.remove('d-none');

    var th = isTH();
    var rows = data.rankings || [];
    document.getElementById('btCmpBhBadge').textContent = 'Buy & Hold (' + data.lookback_days + 'D): ' + fmtPct(data.buy_hold_pct);

    var tbody = document.getElementById('btCompareBody');
    tbody.innerHTML = rows.map(function (r, idx) {
      var rankBadge = idx === 0 ? '🥇' : (idx === 1 ? '🥈' : (idx === 2 ? '🥉' : '#' + (idx + 1)));
      var riskCls = r.risk_level === 'LOW' ? 'ios-badge-low' : (r.risk_level === 'MEDIUM' ? 'ios-badge-medium' : 'ios-badge-high');
      var pnlCls = r.net_profit_pct >= 0 ? 'text-success' : 'text-danger';
      var alphaCls = r.alpha_pct >= 0 ? 'text-success' : 'text-danger';
      return [
        '<tr class="small">',
        '  <td class="fw-bold">' + rankBadge + '</td>',
        '  <td class="fw-bold">' + escHtml(r.label) + ' <span class="text-secondary fw-normal" style="font-size:0.68rem;">(' + escHtml(r.strategy_type) + ')</span></td>',
        '  <td><span class="ios-pill ' + riskCls + '" style="font-size:0.64rem;">' + escHtml(r.risk_level) + '</span></td>',
        '  <td class="text-end fw-bold tabular-nums ' + pnlCls + '">' + fmtPct(r.net_profit_pct) + '</td>',
        '  <td class="text-end tabular-nums ' + alphaCls + '">' + fmtPct(r.alpha_pct) + '</td>',
        '  <td class="text-end tabular-nums text-warning">-' + Number(r.max_drawdown_pct || 0).toFixed(1) + '%</td>',
        '  <td class="text-end tabular-nums">' + Number(r.win_rate_pct || 0).toFixed(0) + '%</td>',
        '  <td class="text-end tabular-nums">' + Number(r.total_trades || 0) + '</td>',
        '  <td class="text-end"><button type="button" class="ios-btn-secondary ios-btn-sm py-0 px-2" style="font-size:0.7rem;" data-inspect-strat="' + escHtml(r.strategy_type) + '">' + (th ? 'ดูกราฟ' : 'Chart') + '</button></td>',
        '</tr>',
      ].join('');
    }).join('');

    tbody.querySelectorAll('[data-inspect-strat]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        var st = btn.getAttribute('data-inspect-strat');
        currentCtx.strategyId = null;
        currentCtx.strategyType = st;
        currentCtx.config = { strategy_type: st, symbol: currentCtx.symbol };
        document.getElementById('btBadgeType').textContent = st;
        setActiveTab('backtest');
        runBacktest();
      });
    });

    // Horizontal Comparison Bar Chart
    if (typeof Chart === 'undefined') return;
    if (compareChart) { compareChart.destroy(); compareChart = null; }
    var pal = (window.IOSUI && window.IOSUI.getChartPalette)
      ? window.IOSUI.getChartPalette()
      : { text: '#1C1C1E', muted: '#8E8E93', grid: 'rgba(120,120,128,0.14)', tooltipBg: 'rgba(28,28,30,0.92)' };

    var labels = rows.map(function (r) { return r.label; }).concat(['Buy & Hold']);
    var vals = rows.map(function (r) { return r.net_profit_pct; }).concat([data.buy_hold_pct]);
    var colors = rows.map(function (r) {
      return r.net_profit_pct >= 0 ? 'rgba(52, 199, 89, 0.82)' : 'rgba(255, 149, 0, 0.78)';
    }).concat(['rgba(31, 95, 168, 0.78)']);

    var plugins = (typeof ChartDataLabels !== 'undefined') ? [ChartDataLabels] : [];
    compareChart = new Chart(document.getElementById('btCompareCanvas').getContext('2d'), {
      type: 'bar',
      data: {
        labels: labels,
        datasets: [{
          label: th ? 'ผลตอบแทน (%)' : 'Return (%)',
          data: vals,
          backgroundColor: colors,
          borderRadius: 8,
          barThickness: 18,
          datalabels: {
            anchor: 'end',
            align: 'end',
            color: pal.text,
            font: { family: "'Prompt', sans-serif", weight: '700', size: 10 },
            formatter: function (v) { return fmtPct(v); },
          },
        }],
      },
      options: {
        indexAxis: 'y',
        responsive: true,
        maintainAspectRatio: false,
        layout: { padding: { top: 4, right: 56, left: 4, bottom: 4 } },
        plugins: {
          legend: { display: false },
          tooltip: {
            backgroundColor: pal.tooltipBg,
            titleColor: pal.text,
            bodyColor: pal.text,
            borderColor: pal.tooltipBorder,
            borderWidth: 1,
            cornerRadius: 10,
            padding: 10,
            titleFont: { family: "'Prompt', sans-serif", weight: '700' },
            bodyFont: { family: "'Prompt', sans-serif" },
            callbacks: { label: function (c) { return fmtPct(c.parsed.x); } },
          },
        },
        scales: {
          x: {
            grace: '14%',
            ticks: { color: pal.muted, font: { family: "'Prompt', sans-serif", size: 10 }, callback: function (v) { return v + '%'; } },
            grid: { color: pal.grid },
            border: { display: false, dash: [4, 4] },
          },
          y: {
            ticks: { color: pal.text, font: { family: "'Prompt', sans-serif", size: 11, weight: '600' } },
            grid: { display: false },
            border: { display: false },
          },
        },
      },
      plugins: plugins,
    });
  }

  function renderCharts(data) {
    if (typeof Chart === 'undefined') return;
    if (eqChart) { eqChart.destroy(); eqChart = null; }
    if (priceChart) { priceChart.destroy(); priceChart = null; }

    var pal = (window.IOSUI && window.IOSUI.getChartPalette)
      ? window.IOSUI.getChartPalette()
      : { text: '#1C1C1E', muted: '#8E8E93', grid: 'rgba(120,120,128,0.14)', tooltipBg: 'rgba(28,28,30,0.92)', tooltipBorder: 'rgba(255,255,255,0.12)' };

    var labels = data.labels || [];
    var eqData = data.equity_curve || [];
    var bhData = data.buy_hold_curve || [];
    var priceData = data.price_curve || [];
    var buyPts = data.buy_markers || [];
    var sellPts = data.sell_markers || [];
    var th = isTH();
    var lastIdx = eqData.length - 1;

    var eqCtx = document.getElementById('btEquityCanvas').getContext('2d');
    var grad = eqCtx.createLinearGradient(0, 0, 0, 240);
    var isProfit = (data.metrics && data.metrics.net_profit_thb >= 0);
    grad.addColorStop(0, isProfit ? 'rgba(52, 199, 89, 0.30)' : 'rgba(255, 59, 48, 0.25)');
    grad.addColorStop(1, isProfit ? 'rgba(52, 199, 89, 0.0)' : 'rgba(255, 59, 48, 0.0)');
    var mainColor = isProfit ? '#34C759' : '#FF3B30';
    var plugins = (typeof ChartDataLabels !== 'undefined') ? [ChartDataLabels] : [];

    eqChart = new Chart(eqCtx, {
      type: 'line',
      data: {
        labels: labels,
        datasets: [
          {
            label: th ? 'กลยุทธ์บอท (THB)' : 'Bot Strategy (THB)',
            data: eqData,
            borderColor: mainColor,
            backgroundColor: grad,
            borderWidth: 2.6,
            fill: true,
            tension: 0.3,
            pointRadius: function (ctx) { return ctx.dataIndex === lastIdx ? 4.5 : 0; },
            pointHoverRadius: 6,
            datalabels: {
              display: function (ctx) { return ctx.dataIndex === lastIdx; },
              align: 'top',
              anchor: 'end',
              color: mainColor,
              font: { family: "'Prompt', sans-serif", weight: '700', size: 11 },
              formatter: function (v) {
                var num = Math.round(Number(v) || 0);
                return (num < 0 ? '-฿' : '฿') + Math.abs(num).toLocaleString();
              },
            },
          },
          {
            label: 'Buy & Hold (THB)',
            data: bhData,
            borderColor: '#1F5FA8',
            borderDash: [5, 4],
            borderWidth: 1.8,
            fill: false,
            tension: 0.3,
            pointRadius: 0,
            pointHoverRadius: 4,
            datalabels: { display: false },
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        layout: { padding: { top: 22, right: 34, left: 4, bottom: 2 } },
        interaction: { mode: 'index', intersect: false },
        plugins: {
          legend: { position: 'top', labels: { color: pal.text, font: { family: "'Prompt', sans-serif", size: 11 }, boxWidth: 12, usePointStyle: true } },
          tooltip: {
            backgroundColor: pal.tooltipBg,
            titleColor: pal.text,
            bodyColor: pal.text,
            borderColor: pal.tooltipBorder,
            borderWidth: 1,
            cornerRadius: 12,
            padding: 10,
            titleFont: { family: "'Prompt', sans-serif", weight: '700' },
            bodyFont: { family: "'Prompt', sans-serif" },
            callbacks: { label: function (ctx) { return ctx.dataset.label + ': ' + fmtTHB(ctx.parsed.y); } },
          },
        },
        scales: {
          x: { ticks: { color: pal.muted, maxTicksLimit: 6, font: { family: "'Prompt', sans-serif", size: 10 } }, grid: { display: false }, border: { display: false } },
          y: { ticks: { color: pal.muted, font: { family: "'Prompt', sans-serif", size: 10 }, callback: function (v) { return '฿' + Number(v).toLocaleString(); } }, grid: { color: pal.grid }, border: { display: false, dash: [4, 4] } },
        },
      },
      plugins: plugins,
    });

    var pCtx = document.getElementById('btPriceCanvas').getContext('2d');
    priceChart = new Chart(pCtx, {
      type: 'line',
      data: {
        labels: labels,
        datasets: [
          { label: th ? 'ราคาจริง (THB)' : 'Price (THB)', data: priceData, borderColor: '#5856D6', borderWidth: 2, fill: false, tension: 0.25, pointRadius: 0, datalabels: { display: false } },
          { label: 'BUY', data: buyPts, borderColor: '#34C759', backgroundColor: '#34C759', pointStyle: 'triangle', pointRadius: 7, pointHoverRadius: 9, showLine: false, datalabels: { display: false } },
          { label: 'SELL', data: sellPts, borderColor: '#FF3B30', backgroundColor: '#FF3B30', pointStyle: 'rectRot', pointRadius: 6, pointHoverRadius: 8, showLine: false, datalabels: { display: false } },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        interaction: { mode: 'index', intersect: false },
        plugins: {
          legend: { position: 'top', labels: { color: pal.text, font: { family: "'Prompt', sans-serif", size: 11 }, usePointStyle: true, boxWidth: 10 } },
          tooltip: {
            backgroundColor: pal.tooltipBg,
            titleColor: pal.text,
            bodyColor: pal.text,
            borderColor: pal.tooltipBorder,
            borderWidth: 1,
            cornerRadius: 12,
            padding: 10,
            titleFont: { family: "'Prompt', sans-serif", weight: '700' },
            bodyFont: { family: "'Prompt', sans-serif" },
            callbacks: {
              label: function (ctx) {
                if (ctx.parsed.y == null) return null;
                return ctx.dataset.label + ': ฿' + Number(ctx.parsed.y).toLocaleString('en-US', { maximumFractionDigits: 2 });
              },
            },
          },
        },
        scales: {
          x: { ticks: { color: pal.muted, maxTicksLimit: 5, font: { family: "'Prompt', sans-serif", size: 10 } }, grid: { display: false } },
          y: { ticks: { color: pal.muted, font: { family: "'Prompt', sans-serif", size: 10 }, callback: function (v) { return '฿' + Number(v).toLocaleString(); } }, grid: { color: pal.grid } },
        },
      },
    });
  }

  function showModal(title, subtitle, symbol, stype, tab) {
    ensureModal();
    stopAutoRefresh();
    var base = parsePair(symbol).base;
    document.getElementById('btCoinBadge').textContent = base.slice(0, 4);
    document.getElementById('btBadgeType').textContent = stype || 'BOT';
    document.getElementById('btTitle').textContent = title;
    document.getElementById('btSubtitle').textContent = subtitle;
    document.getElementById('btSlInput').value = '';
    document.getElementById('btTpInput').value = '';

    var forwardBtn = modalEl.querySelector('[data-bt-tab="forward"]');
    if (forwardBtn) forwardBtn.style.opacity = currentCtx.strategyId ? '1' : '0.45';

    setActiveTab(tab || 'backtest');
    if (window.bootstrap && window.bootstrap.Modal) {
      window.bootstrap.Modal.getOrCreateInstance(modalEl).show();
    }
  }

  window.BacktestModal = {
    openForBot: function (strategyId, symbol, strategyType, defaultTab) {
      currentCtx.strategyId = Number(strategyId) || null;
      currentCtx.config = null;
      currentCtx.symbol = symbol || 'BTC_THB';
      currentCtx.strategyType = strategyType || 'DCA';
      currentCtx.lastBacktest = null;
      currentCtx.lastForward = null;
      currentCtx.lastCompare = null;

      var th = isTH();
      showModal(
        'Strategy Lab • ' + parsePair(currentCtx.symbol).display,
        th ? 'วิเคราะห์ Backtest ย้อนหลัง • Forward Test ตลาดสด • เทียบ 9 กลยุทธ์' : 'Historical Backtest • Live Forward Test • 9-Strategy Comparison',
        currentCtx.symbol,
        currentCtx.strategyType,
        defaultTab || 'backtest'
      );

      if (defaultTab === 'forward') runForwardTest();
      else if (defaultTab === 'compare') runCompareAll();
      else runBacktest();
    },

    openForConfig: function (configObj) {
      currentCtx.strategyId = null;
      currentCtx.config = configObj || {};
      currentCtx.symbol = (configObj && configObj.symbol) || 'BTC_THB';
      currentCtx.strategyType = (configObj && configObj.strategy_type) || 'DCA';
      currentCtx.lastBacktest = null;
      currentCtx.lastForward = null;
      currentCtx.lastCompare = null;

      var th = isTH();
      showModal(
        (th ? 'ทดสอบก่อนสร้าง • ' : 'Pre-Flight Lab • ') + parsePair(currentCtx.symbol).display,
        th ? 'จำลองผลกำไรขาดทุนจากราคาจริงย้อนหลังบน Bitkub เพื่อช่วยตัดสินใจ' : 'Simulate PnL on real Bitkub history before creating the bot',
        currentCtx.symbol,
        currentCtx.strategyType,
        'backtest'
      );
      runBacktest();
    },
  };

  window.addEventListener('langchange', function () {
    if (!modalEl) return;
    var th = isTH();
    var sub = document.getElementById('btSubtitle');
    if (sub) {
      sub.textContent = currentCtx.strategyId
        ? (th ? 'วิเคราะห์ Backtest ย้อนหลัง • Forward Test ตลาดสด • เทียบ 9 กลยุทธ์' : 'Historical Backtest • Live Forward Test • 9-Strategy Comparison')
        : (th ? 'จำลองผลกำไรขาดทุนจากราคาจริงย้อนหลังบน Bitkub เพื่อช่วยตัดสินใจ' : 'Simulate PnL on real Bitkub history before creating the bot');
    }
    var runBtn = document.getElementById('btRunBtn');
    if (runBtn) runBtn.innerHTML = '<i class="fas fa-play me-1"></i>' + (th ? 'รันใหม่' : 'Run');
  });

  window.addEventListener('themechange', function () {
    if (!modalEl || !modalEl.classList.contains('show')) return;
    if (currentCtx.tab === 'compare' && currentCtx.lastCompare) {
      renderCompareResults(currentCtx.lastCompare);
    } else if (currentCtx.tab === 'forward' && currentCtx.lastForward) {
      renderCharts(currentCtx.lastForward);
    } else if (currentCtx.lastBacktest) {
      renderCharts(currentCtx.lastBacktest);
    }
  });
})();
