"""True-black Vignelli OS console backed by /summary and /console/state."""

from html import escape
import json

import console_store
import fit_analytics


class VignelliTheme:
    """Design tokens and layout rules for the pure OLED black Swiss Grid OS."""

    CSS = """
  :root{
    --bg:#000000; --cell:#07080b; --cell-2:#0b0d12; --rule:#1c2029; --rule-hard:#2e3442;
    --ink:#f4f5f7; --dim:#7e8796; --amber:#eba12a; --green:#2bc47d; --red:#eb5757;
  }
  *{box-sizing:border-box;scrollbar-width:thin;scrollbar-color:#232834 #000000}
  ::-webkit-scrollbar{width:6px;height:6px}
  ::-webkit-scrollbar-track{background:#000000}
  ::-webkit-scrollbar-thumb{background:#232834;border-radius:0;border:1px solid #000000}
  ::-webkit-scrollbar-thumb:hover{background:#eba12a}
  ::-webkit-scrollbar-corner{background:#000000}

  html,body{margin:0;height:100%;background:var(--bg);color:var(--ink);font:12.5px/1.4 'Helvetica Neue','Inter',system-ui,sans-serif;font-variant-numeric:tabular-nums;-webkit-font-smoothing:antialiased}
  .mono{font-family:'JetBrains Mono','Cascadia Mono',Consolas,monospace;font-variant-numeric:tabular-nums}
  .caps{font-size:9.5px;font-weight:700;letter-spacing:.08em;text-transform:uppercase;color:var(--dim)}

  .os-shell{display:grid;grid-template-columns:232px minmax(0,1fr);height:100vh;overflow:hidden;background:var(--bg)}
  .os-rail{background:var(--bg);border-right:1px solid var(--rule-hard);display:flex;flex-direction:column;justify-content:space-between;padding:12px 12px 10px;gap:10px;overflow-y:auto}
  .rail-top{display:flex;flex-direction:column;gap:12px}
  .rail-brand{display:flex;flex-direction:column;gap:8px;padding-bottom:10px;border-bottom:2px solid var(--ink)}
  .rail-brand h1{margin:0;font-size:14px;font-weight:800;letter-spacing:.09em;text-transform:uppercase;cursor:pointer}
  .rail-sec{display:flex;flex-direction:column;gap:5px}

  .os-tabs{display:flex;flex-direction:column;gap:4px}
  .tab-btn,.os-btn,.cat-btn{appearance:none;border:1px solid var(--rule-hard);background:var(--cell);color:var(--dim);padding:7px 9px;font:10.5px/1.15 'JetBrains Mono','Cascadia Mono',Consolas,monospace;font-weight:700;letter-spacing:.05em;text-transform:uppercase;cursor:pointer;transition:border-color .12s,color .12s,background .12s;text-decoration:none;display:flex;align-items:center;justify-content:space-between;gap:6px;width:100%;text-align:left}
  .tab-btn:hover,.os-btn:hover,.cat-btn:hover{border-color:var(--ink);color:var(--ink)}
  .tab-btn.active,.cat-btn.active{border-color:var(--amber);background:#120e05;color:var(--amber)}
  .os-btn.primary{border-color:var(--amber);color:var(--amber);justify-content:center}
  .os-btn.danger{border-color:var(--red);color:var(--red);justify-content:center}

  .nav-drop{display:flex;flex-direction:column}
  .nav-menu{display:none;flex-direction:column;border:1px solid var(--rule-hard);border-top:0;background:var(--bg)}
  .nav-drop.open .nav-menu{display:flex}
  .nav-item{appearance:none;border:0;border-bottom:1px solid var(--rule);background:var(--bg);color:var(--dim);padding:6px 10px 6px 14px;text-align:left;font:10px/1.2 'JetBrains Mono','Cascadia Mono',Consolas,monospace;font-weight:700;letter-spacing:.05em;text-transform:uppercase;cursor:pointer;text-decoration:none;display:flex;justify-content:space-between;align-items:center;gap:8px}
  .nav-item:last-child{border-bottom:0}
  .nav-item:hover{background:var(--cell-2);color:var(--ink)}
  .nav-item.active{color:var(--amber);background:#120e05}

  .cat-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:4px}
  .cat-btn{padding:5px 7px;font-size:9.5px;justify-content:center}
  .cat-btn.span-2{grid-column:1 / -1}

  .rail-foot{display:flex;flex-direction:column;gap:7px;padding-top:10px;border-top:1px solid var(--rule-hard)}
  .pager-group{display:grid;grid-template-columns:auto 1fr auto;align-items:center;border:1px solid var(--rule-hard);background:var(--cell)}
  .pager-group button{appearance:none;border:0;background:transparent;color:var(--dim);padding:6px 8px;font:10px/1 'JetBrains Mono',monospace;font-weight:700;cursor:pointer}
  .pager-group button:hover{color:var(--amber);background:var(--cell-2)}
  .pager-group span{padding:6px 6px;border-left:1px solid var(--rule);border-right:1px solid var(--rule);font:10px/1 'JetBrains Mono',monospace;color:var(--ink);letter-spacing:.05em;text-transform:uppercase;text-align:center}

  .status-pill{padding:5px 8px;border:1px solid var(--rule-hard);background:var(--cell-2);font-size:10px;font-weight:700;letter-spacing:.06em;text-align:center}
  .status-pill.ok{border-color:var(--green);color:var(--green)}
  .status-pill.bad{border-color:var(--red);color:var(--red)}

  .os-main{display:flex;flex-direction:column;min-width:0;height:100vh;overflow:hidden;background:var(--bg)}
  .ticker{display:flex;align-items:center;border-bottom:1px solid var(--rule-hard);background:var(--cell);font-size:10.5px;color:var(--dim);flex-shrink:0;overflow:hidden;white-space:nowrap;height:28px}
  .ticker-track{display:inline-flex;align-items:center;gap:22px;padding-right:22px;width:max-content;animation:tickerScroll 38s linear infinite}
  .ticker:hover .ticker-track{animation-play-state:paused}
  @keyframes tickerScroll{from{transform:translateX(0)}to{transform:translateX(-50%)}}
  .ticker-sep{color:var(--amber);font-weight:700}
  .ticker b{color:var(--ink)}
  .ticker-focus{display:none}
  .focus-mode .ticker{height:auto;min-height:27px;padding:4px 12px;background:var(--bg);white-space:normal}
  .focus-mode .ticker-track{display:none}
  .focus-mode .ticker-focus{display:flex;flex-wrap:wrap;align-items:center;gap:4px 16px}
  .ticker-focus .focus-indicator{color:var(--amber);font-weight:700}
  @media(prefers-reduced-motion:reduce){.ticker-track{animation:none}}

  .view{display:none;flex:1;min-height:0;overflow-y:auto}
  .view.active{display:block;animation:pageTurn .14s ease-out}
  #view-home.active{display:flex;flex-direction:column;overflow:hidden}
  @keyframes pageTurn{from{opacity:.35;transform:translateX(8px)}to{opacity:1;transform:translateX(0)}}

  .view-single{padding:16px;display:flex;flex-direction:column;gap:12px;max-width:1680px;margin:0 auto}

  .tile-grid{flex:1;min-height:0;display:grid;grid-template-columns:repeat(4,minmax(0,1fr));grid-auto-rows:minmax(232px,1fr);grid-auto-flow:dense;gap:0;background:var(--bg);overflow-y:auto;overflow-x:hidden}
  .tile-grid.filtered{grid-auto-rows:minmax(232px,auto);align-content:start;background:var(--bg)}

  .tile{background:var(--cell);padding:12px 14px;display:flex;flex-direction:column;justify-content:space-between;gap:8px;min-width:0;min-height:0;cursor:pointer;transition:background .12s;overflow:hidden;border-right:1px solid var(--rule-hard);border-bottom:1px solid var(--rule-hard)}
  .tile:hover{background:var(--cell-2)}
  .tile.pinned{box-shadow:inset 2px 0 0 var(--amber)}
  .tile.span-2x1{grid-column:span 2}
  .tile.span-2x2{grid-column:span 2;grid-row:span 2;background:#050608}
  .tile.span-2x2:hover{background:var(--cell-2)}

  .tile-top{display:flex;justify-content:space-between;align-items:center;gap:8px}
  .tile-cat{font-size:9.5px;font-weight:700;letter-spacing:.08em;text-transform:uppercase;color:var(--amber)}
  .tile-badge{font-size:9px;font-weight:700;letter-spacing:.07em;text-transform:uppercase;padding:2px 6px;border:1px solid var(--rule-hard);background:var(--bg)}
  .tile-badge.live{border-color:var(--green);color:var(--green)}
  .tile-badge.issue,.tile-badge.offline{border-color:var(--red);color:var(--red)}
  .tile-badge.pending{border-color:var(--amber);color:var(--amber)}
  .tile-badge.standby{color:var(--dim)}

  .tile-title{font-size:13.5px;font-weight:800;letter-spacing:.03em;margin:3px 0 0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
  .tile.span-2x2 .tile-title{font-size:16px}
  .tile-sub{font-size:10.5px;color:var(--dim);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}

  .tile-metric{display:flex;justify-content:space-between;align-items:baseline;gap:6px;border-top:1px solid var(--rule);border-bottom:1px solid var(--rule);padding:6px 0}
  .tile-metric b{min-width:0;font-size:14px;overflow-wrap:anywhere;text-align:right}
  .tile.span-2x2 .tile-metric b{font-size:19px}

  .tile-hero-extra{display:flex;flex-direction:column;gap:8px;flex:1;justify-content:center;min-height:0}
  svg.hero-chart{width:100%;height:96px;display:block;background:#020305;border:1px solid var(--rule)}
  .hero-kpis,.tile-mini-kpis{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:1px;background:var(--rule);border:1px solid var(--rule)}
  .tile-mini-kpis.cols-2{grid-template-columns:repeat(2,minmax(0,1fr))}
  .hero-kpis div,.tile-mini-kpis div{background:var(--bg);padding:5px 7px;min-width:0}
  .hero-kpis span,.tile-mini-kpis span{display:block;font-size:9px;color:var(--dim);text-transform:uppercase;letter-spacing:.06em;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
  .hero-kpis b,.tile-mini-kpis b{display:block;font-size:11.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
  .tile-mini-list{display:flex;flex-direction:column;border-top:1px solid var(--rule)}
  .tile-mini-row{display:flex;justify-content:space-between;align-items:center;gap:8px;padding:4px 0;border-bottom:1px solid var(--rule);font-size:10.5px}
  .tile-mini-row:last-child{border-bottom:0}
  .tile-mini-row span{color:var(--dim);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
  .tile-mini-row b{font-weight:700;white-space:nowrap;max-width:65%;overflow:hidden;text-overflow:ellipsis}
  .wl-wrap{display:flex;flex-direction:column;gap:6px;flex:1;min-height:0}
  .wl-bar{display:flex;gap:4px;align-items:center}
  .wl-input{flex:1;min-width:0;background:var(--bg);border:1px solid var(--rule-hard);color:var(--ink);padding:4px 7px;font:10.5px/1.2 'JetBrains Mono',monospace;text-transform:uppercase}
  .wl-input:focus{outline:none;border-color:var(--amber)}
  .wl-list{display:flex;flex-direction:column;overflow-y:auto;flex:1;min-height:0;border-top:1px solid var(--rule)}
  .wl-row{display:grid;grid-template-columns:1fr auto auto auto;align-items:center;gap:10px;padding:4px 0;border-bottom:1px solid var(--rule);font-size:11px}
  .wl-row:last-child{border-bottom:0}
  .wl-sym{font-weight:700;color:var(--ink);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
  .wl-sym small{color:var(--dim);font-weight:400;margin-left:5px;font-size:9.5px}
  .wl-del{appearance:none;border:0;background:transparent;color:var(--dim);cursor:pointer;font:11px/1 'JetBrains Mono',monospace;padding:0 3px}
  .wl-del:hover{color:var(--red)}

  [data-tile-id="os-notes"] .tile-metric{display:none}
  .quick-inbox form{display:flex;gap:5px;margin:5px 0}
  .quick-inbox input{min-width:0;flex:1;background:var(--bg);border:1px solid var(--rule-hard);color:var(--ink);padding:5px}
  .quick-inbox article{border-top:1px solid var(--rule-hard);padding:6px 0;white-space:pre-wrap}
  .quick-inbox small{display:block;color:var(--dim);margin:4px 0}
  .quick-inbox b{color:var(--amber);background:var(--bg);padding:2px}
  .quick-inbox button{margin:2px}
  .quick-inbox{flex:1;cursor:auto;min-height:0;overflow:auto;overflow-wrap:anywhere;font-size:10.5px}
  .tile-desc{font-size:10.5px;color:var(--dim);line-height:1.3;margin:0;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
  .tile-foot{display:flex;flex-shrink:0;justify-content:space-between;align-items:center;gap:8px;font-size:9.5px;color:var(--dim)}
  .tile-foot span{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
  .tile-actions{display:flex;gap:6px;flex-shrink:0}
  .tile-mini-btn{appearance:none;border:1px solid var(--rule-hard);background:var(--bg);color:var(--dim);padding:2px 6px;font:9px/1.2 'JetBrains Mono',monospace;text-transform:uppercase;cursor:pointer}
  .tile-mini-btn:hover{border-color:var(--amber);color:var(--amber)}

  .z-head{display:flex;justify-content:space-between;align-items:baseline;border-bottom:1px solid var(--ink);padding-bottom:6px}
  .z-head strong{font-size:12.5px;font-weight:800;letter-spacing:.05em;text-transform:uppercase}
  .z-head span{font-size:10px;color:var(--amber);font-weight:700;letter-spacing:.07em;text-transform:uppercase}

  .k4{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:1px;background:var(--rule);border:1px solid var(--rule)}
  .k{background:var(--cell);padding:8px 10px;min-width:0}
  .k b{display:block;font-size:15px;margin-top:3px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
  .k small{display:block;font-size:10px;color:var(--dim);margin-top:1px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
  .up{color:var(--green)}.dn{color:var(--red)}.warn{color:var(--amber)}

  .split-even{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;min-width:0}
  .pane{border:1px solid var(--rule);background:var(--cell);padding:10px;min-width:0}
  .pane-t{display:flex;justify-content:space-between;align-items:center;margin-bottom:7px;padding-bottom:4px;border-bottom:1px solid var(--rule)}
  .scroll{overflow:auto;max-height:260px}
  .scroll-tall{overflow:auto;max-height:520px}
  table{width:100%;border-collapse:collapse;font-size:11.5px}
  th,td{padding:5px 6px;border-bottom:1px solid var(--rule);text-align:left;white-space:nowrap}
  th{font-size:9.5px;text-transform:uppercase;letter-spacing:.07em;color:var(--dim);position:sticky;top:0;background:var(--cell)}
  tr:last-child td{border-bottom:0}
  .clip{max-width:210px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
  .clip-wide{max-width:440px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}

  svg.chart-lg{width:100%;height:190px;display:block;background:#030406;border:1px solid var(--rule)}
  .raw-links{display:flex;flex-wrap:wrap;gap:12px;font-size:11px}
  .raw-links a{color:var(--dim);text-decoration:none;border-bottom:1px solid var(--rule-hard);padding-bottom:1px}
  .raw-links a:hover{color:var(--amber);border-color:var(--amber)}

  .modal-backdrop{position:fixed;inset:0;background:rgba(0,0,0,.84);display:none;align-items:center;justify-content:center;padding:16px;z-index:50}
  .modal-backdrop.open{display:flex}
  .modal{width:100%;max-width:560px;background:var(--bg);border:1px solid var(--amber);padding:16px;display:flex;flex-direction:column;gap:12px}
  .form-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}
  .field{display:flex;flex-direction:column;gap:4px}
  .field.full{grid-column:1 / -1}
  .field label{font-size:9.5px;font-weight:700;letter-spacing:.08em;text-transform:uppercase;color:var(--dim)}
  .field input,.field select,.field textarea{background:var(--cell);border:1px solid var(--rule-hard);color:var(--ink);padding:7px 8px;font:12px/1.35 'JetBrains Mono',monospace}
  .field input:focus,.field select:focus,.field textarea:focus{outline:none;border-color:var(--amber)}
  .modal-foot{display:flex;justify-content:space-between;align-items:center;gap:8px;border-top:1px solid var(--rule);padding-top:10px}

  .fit-prog-track{height:4px;background:var(--rule);overflow:hidden;margin-top:4px}
  .fit-prog-fill{height:100%;background:var(--amber);transition:width .18s}
  .fit-prog-fill.up{background:var(--green)}
  .fit-cmd-bar{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:8px;padding:8px 12px;border:1px solid var(--rule-hard);background:var(--cell)}
  .fit-bento{display:grid;grid-template-columns:repeat(12,minmax(0,1fr));gap:12px;align-items:stretch;min-width:0}
  .fit-col-12{grid-column:span 12;min-width:0}
  .fit-col-8{grid-column:span 8;min-width:0;display:flex;flex-direction:column}
  .fit-col-7{grid-column:span 7;min-width:0;display:flex;flex-direction:column;gap:12px}
  .fit-col-5{grid-column:span 5;min-width:0;display:flex;flex-direction:column}
  .fit-col-4{grid-column:span 4;min-width:0;display:flex;flex-direction:column}
  svg.chart-md{width:100%;height:158px;display:block;background:#030406;border:1px solid var(--rule)}
  .form-grid.fit-4{grid-template-columns:repeat(4,minmax(0,1fr));gap:8px}
  .field.span-2{grid-column:span 2}
  .fit-toolbar{display:flex;flex-wrap:wrap;align-items:center;gap:6px}
  .fit-input-sm{background:var(--bg);border:1px solid var(--rule-hard);color:var(--ink);padding:4px 7px;font:10.5px/1.2 'JetBrains Mono',monospace}
  .fit-input-sm:focus{outline:none;border-color:var(--amber)}
  .fit-seg{display:inline-flex;border:1px solid var(--rule-hard);background:var(--bg)}
  .fit-seg button{appearance:none;border:0;border-right:1px solid var(--rule-hard);background:transparent;color:var(--dim);padding:3px 8px;font:9.5px/1.2 'JetBrains Mono',monospace;font-weight:700;text-transform:uppercase;cursor:pointer}
  .fit-seg button:last-child{border-right:0}
  .fit-seg button.active{background:#120e05;color:var(--amber)}
  .fit-meter-list{display:grid;gap:5px;margin-top:4px}
  .fit-meter-row{display:grid;grid-template-columns:76px 1fr 122px;align-items:center;gap:8px;font-size:10.5px;padding:4px 5px;border:1px solid transparent;cursor:pointer}
  .fit-meter-row:hover{background:var(--cell-2);border-color:var(--rule-hard)}
  .fit-meter-row.active{background:#120e05;border-color:var(--amber)}
  .fit-act-scroll{flex:1;min-height:0;max-height:372px;overflow-y:auto;border-top:1px solid var(--rule);margin-top:6px}
  .fit-act-row{display:grid;grid-template-columns:minmax(95px,1.25fr) 32px 1fr 104px;align-items:center;gap:7px;padding:4px 5px;border-bottom:1px solid var(--rule);font-size:10.5px;cursor:pointer;transition:background .1s}
  .fit-act-row:hover{background:var(--cell-2)}
  .fit-act-row.active{background:#120e05;outline:1px solid var(--amber)}
  .fit-act-row:last-child{border-bottom:0}
  .fit-act-name{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
  .fit-act-name small{color:var(--dim);font-size:8.5px;margin-left:4px;text-transform:uppercase}
  .fit-act-foot{display:flex;justify-content:space-between;align-items:center;gap:8px;padding:7px 5px;font-size:10px;color:var(--dim);border-top:1px solid var(--rule-hard)}
  .fit-cat-hdr{padding:5px 5px 3px;background:var(--bg);border-bottom:1px solid var(--rule-hard);display:flex;justify-content:space-between;align-items:center;font-size:9.5px;font-weight:700;letter-spacing:.07em;text-transform:uppercase;color:var(--amber);position:sticky;top:0;z-index:2}
  .fit-pill-bar{display:flex;flex-wrap:wrap;gap:4px;margin-top:4px}
  .fit-pill,.fit-chip{appearance:none;border:1px solid var(--rule-hard);background:var(--bg);color:var(--dim);padding:2px 6px;font:9px/1.2 'JetBrains Mono',monospace;font-weight:700;text-transform:uppercase;cursor:pointer}
  .fit-pill:hover,.fit-chip:hover{border-color:var(--ink);color:var(--ink)}
  .fit-pill.active,.fit-chip.active{border-color:var(--amber);background:#120e05;color:var(--amber)}
  .fit-scope-bar{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:8px;padding:8px 12px;border:1px solid var(--rule-hard);background:var(--bg)}
  .fit-active-bar{display:none;flex-wrap:wrap;align-items:center;gap:6px;padding:6px 10px;border:1px solid var(--amber);background:#120e05;font:10px/1.2 'JetBrains Mono',monospace}
  .fit-active-bar.open{display:flex}
  .fit-tag-btn{appearance:none;border:1px solid var(--amber);background:var(--bg);color:var(--amber);padding:2px 7px;font:9.5px/1.2 'JetBrains Mono',monospace;font-weight:700;text-transform:uppercase;cursor:pointer}
  .fit-tag-btn:hover{background:#211706}
  .fit-readout{min-height:22px;display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:8px;padding:5px 2px 0;margin-top:6px;border-top:1px solid var(--rule);font:10.5px/1.3 'JetBrains Mono',monospace;color:var(--dim)}
  .fit-readout.pinned{border-top-color:var(--amber);color:var(--ink)}
  th.th-sort{cursor:pointer;user-select:none}
  th.th-sort:hover{color:var(--ink)}
  th.th-sort.active{color:var(--amber)}
  svg.chart-lg,svg.chart-md{touch-action:pan-y;cursor:crosshair}
  .fit-badge{display:inline-block;padding:1px 5px;border:1px solid var(--rule-hard);font-size:9px;font-weight:700;text-transform:uppercase;letter-spacing:.05em}
  .fit-badge.workout{border-color:var(--amber);color:var(--amber)}
  .fit-badge.metric{border-color:var(--green);color:var(--green)}
  .fit-badge.both{border-color:var(--ink);color:var(--ink)}

  /* Subtle Nostromo / HAL / Swiss-grid tactical telemetry accents */
  #view-fit-dash .pane{position:relative;background-image:linear-gradient(var(--rule-hard),var(--rule-hard)),linear-gradient(var(--rule-hard),var(--rule-hard)),linear-gradient(var(--rule-hard),var(--rule-hard)),linear-gradient(var(--rule-hard),var(--rule-hard));background-size:9px 1px,1px 9px,9px 1px,1px 9px;background-position:0 0,0 0,100% 0,100% 0;background-repeat:no-repeat}
  #view-fit-dash .pane:hover{background-image:linear-gradient(var(--amber),var(--amber)),linear-gradient(var(--amber),var(--amber)),linear-gradient(var(--amber),var(--amber)),linear-gradient(var(--amber),var(--amber))}
  .oracle-eye{display:inline-block;width:9px;height:9px;border-radius:50%;border:1px solid var(--amber);background:radial-gradient(circle,#ffdf9a 0%,var(--amber) 48%,#2b1600 100%);box-shadow:0 0 8px rgba(235,161,42,.5);flex-shrink:0;vertical-align:middle}
  .oracle-eye.scanning{animation:oraclePulse .7s ease-in-out infinite}
  @keyframes oraclePulse{0%,100%{transform:scale(.9);box-shadow:0 0 6px rgba(235,161,42,.45)}50%{transform:scale(1.18);box-shadow:0 0 14px rgba(235,161,42,.95)}}
  tr.fit-row-locked td{background:#140f04 !important}
  tr.fit-row-locked td:first-child{box-shadow:inset 3px 0 0 var(--amber)}
  .fit-lock-btn{appearance:none;border:1px solid var(--rule-hard);background:var(--bg);color:var(--dim);padding:1px 5px;font:9.5px/1.2 'JetBrains Mono',monospace;font-weight:700;cursor:pointer}
  .fit-lock-btn.active,.fit-lock-btn:hover{border-color:var(--amber);color:var(--amber);background:#120e05}

  .brief-bar{display:none;flex-direction:column;gap:6px;padding:9px 12px;border-bottom:1px solid var(--amber);background:#07080b;font:11px/1.4 'JetBrains Mono',monospace}
  .brief-bar.open{display:flex;animation:pageTurn .14s ease-out;max-height:38vh;overflow:auto;flex-shrink:0}
  #jarvis-banner{flex-shrink:0;min-width:0}
  .jarvis-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(220px,100%),1fr));gap:1px;background:var(--rule-hard)}
  .jarvis-call{padding:8px;background:var(--bg);overflow-wrap:anywhere}
  .jarvis-call strong{color:var(--amber)}
  .jarvis-call p{margin:4px 0;color:var(--ink)}
  .jarvis-call button{margin:4px 6px 0 0}
  .jarvis-footer{margin-top:6px;overflow-wrap:anywhere}
  .home-strip{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:8px;padding:6px 14px;border-bottom:1px solid var(--rule-hard);background:var(--bg);flex-shrink:0}
  .focus-controls{display:flex;flex-wrap:wrap;align-items:center;gap:8px}
  #focus-toggle[aria-pressed="true"]{border-color:var(--amber);color:var(--amber)}
  #focus-toggle:disabled{opacity:.55;cursor:default}
  .zyte-list,.cloud-stack{list-style:none;margin:0;padding:0}
  .zyte-list li{display:flex;flex-wrap:wrap;align-items:center;gap:5px 10px;padding:8px 0;border-top:1px solid var(--rule);font-size:11px}
  .zyte-title{flex:1 1 230px;min-width:0;overflow-wrap:anywhere}
  .zyte-title a{color:var(--ink);text-underline-offset:3px}
  .zyte-title a:hover{color:var(--amber)}
  .zyte-list time,.zyte-message{color:var(--dim);font-size:10.5px}
  .zyte-message{margin:4px 0 8px}
  .cloud-stack{display:flex;flex-wrap:wrap;gap:6px 16px}
  .cloud-stack li{display:flex;align-items:center;gap:6px;font-size:11px}
  .fleet-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,225px),1fr));gap:8px}
  .fleet-card,.snippet-row{border:1px solid var(--rule-hard);background:var(--cell-2);padding:8px;overflow-wrap:anywhere}
  .fleet-card p{margin:5px 0;color:var(--dim)}
  .snippet-row{display:flex;align-items:center;justify-content:space-between;gap:6px 12px;flex-wrap:wrap;margin-bottom:6px}
  .snippet-row code{display:block;color:var(--dim)}
  .tbl-tools{display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin-bottom:7px}
  .tbl-tools input{flex:1;min-width:140px;background:var(--bg);border:1px solid var(--rule-hard);color:var(--ink);padding:4px 7px;font:10.5px/1.2 'JetBrains Mono',monospace}
  .tbl-tools input:focus{outline:none;border-color:var(--amber)}
  .oracle-panel{display:none;flex-direction:column;gap:9px;padding:10px 12px;border:1px solid var(--amber);background:#050609}
  .oracle-panel.open{display:flex;animation:pageTurn .14s ease-out}
  .oracle-hud-head{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:8px;padding-bottom:7px;border-bottom:1px solid var(--rule-hard)}
  .oracle-cmd-row{display:flex;align-items:center;gap:6px;border:1px solid var(--rule-hard);background:var(--bg);padding:5px 8px}
  .oracle-cmd-row:focus-within{border-color:var(--amber)}
  .oracle-cmd-row input{flex:1;min-width:0;border:0;background:transparent;color:var(--ink);font:11.5px/1.3 'JetBrains Mono',monospace;outline:none}
  .oracle-cards{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:8px}
  .oracle-card{background:var(--cell);border:1px solid var(--rule-hard);padding:7px 9px;display:flex;flex-direction:column;gap:2px}
  .oracle-card b{font-size:13px;line-height:1.2}
  .oracle-card small{color:var(--dim);font-size:9.5px}
  .oracle-out{border:1px solid var(--rule-hard);background:var(--bg);padding:10px;display:flex;flex-direction:column;gap:8px;font:11px/1.42 'JetBrains Mono',monospace}
  .oracle-signal{color:var(--ink);font-weight:700;font-size:12px}
  .oracle-bullets{margin:0;padding-left:15px;color:var(--ink);display:grid;gap:4px;font-size:11px}
  .oracle-bullets li::marker{color:var(--amber)}
  .oracle-directive{padding:7px 9px;border:1px solid var(--amber);background:#120e05;color:var(--amber);font-size:11px}
  .oracle-scan{height:2px;background:linear-gradient(90deg,transparent,var(--amber),transparent);background-size:45% 100%;animation:oracleSweep .9s linear infinite}
  @keyframes oracleSweep{from{background-position:-45% 0}to{background-position:145% 0}}

  @media(min-width:2000px){
    .view-single{max-width:2260px;padding:20px;gap:14px}
    .tile,.pane{padding:14px 16px}
    .k b{font-size:17px}
    table{font-size:12.5px}
  }
  @media(max-width:1200px){
    .fit-col-8,.fit-col-7,.fit-col-5,.fit-col-4{grid-column:span 12}
    .fit-act-scroll{max-height:320px}
  }
  @media(max-width:1100px){
    .os-shell{grid-template-columns:minmax(0,1fr);height:auto;overflow:auto}
    .os-rail{border-right:0;border-bottom:1px solid var(--rule-hard)}
    .os-main{height:auto;overflow:visible}
    .tile-grid{grid-template-columns:repeat(2,minmax(0,1fr));grid-auto-rows:minmax(205px,auto)}
    .split-even,.form-grid,.oracle-cards{grid-template-columns:repeat(2,minmax(0,1fr))}
    .form-grid.fit-4{grid-template-columns:repeat(2,minmax(0,1fr))}
  }
  @media(max-width:640px){
    body{padding:env(safe-area-inset-top) env(safe-area-inset-right) env(safe-area-inset-bottom) env(safe-area-inset-left)}
    .view-single{padding:10px;gap:10px}
    .view,.tile-grid{overflow-wrap:anywhere}
    .tile-grid{grid-template-columns:minmax(0,1fr);grid-auto-rows:minmax(190px,auto)}
    .tile-grid.filtered{grid-auto-rows:minmax(185px,auto)}
    .tile.span-2x1,.tile.span-2x2{grid-column:span 1;grid-row:span 1}
    .split-even{grid-template-columns:minmax(0,1fr)}
    .z-head,.pane-t,.fit-seg{flex-wrap:wrap;gap:6px}
    .k4,.form-grid.fit-4,.oracle-cards{grid-template-columns:repeat(2,minmax(0,1fr))}
    .field.span-2{grid-column:span 1}
    .field input,.field select,.field textarea,.oracle-cmd-row input,.fit-input-sm,.tbl-tools input,.wl-input{font-size:16px;padding:9px 10px;max-width:100%}
    button,input:not([type=checkbox]):not([type=radio]),select,.nav-item,.raw-links a,.tile-mini-btn,th.th-sort,.fit-act-row,.fit-meter-row{min-height:44px}
    button:not(.tab-btn):not(.os-btn):not(.cat-btn):not(.nav-item),.tile-mini-btn{min-width:44px}
    th.th-sort{height:44px}
    .raw-links a,.tile-mini-btn{display:inline-flex;align-items:center;justify-content:center}
    .modal-backdrop{padding:max(10px,env(safe-area-inset-top)) max(10px,env(safe-area-inset-right)) max(10px,env(safe-area-inset-bottom)) max(10px,env(safe-area-inset-left))}
    .modal{max-height:100%;overflow:auto}
    .fit-cmd-bar .os-btn{min-height:44px;padding:8px 10px}
    .fit-chip,.fit-tag-btn,.fit-lock-btn{padding:6px 10px;display:inline-flex;align-items:center}
    .fit-meter-row{grid-template-columns:64px 1fr 100px;gap:6px}
    .fit-act-row{grid-template-columns:minmax(78px,1fr) 28px 1fr 86px;gap:5px}
  }
"""


class ConsoleHtmlBuilder:
    """Composable OOP builder for YM // Console views and reusable grid panes."""

    @staticmethod
    def render_termius_snippets():
        snippets = (
            ("Ubuntu Ops Audit", "sudo bash /opt/trading-paper/scripts/ubuntu_server_audit.sh"),
            ("Service Status & RAM", "systemctl status trading-paper-web.service --no-pager && "
             "ps -o pid,rss,vsz,comm -p $(systemctl show -p MainPID --value trading-paper-web.service)"),
            ("Run Backup & Watchdog", "set -a && source /etc/trading-paper/github.env && set +a && "
             "python3 /opt/trading-paper/ops_watchdog_backup.py"),
            ("Restart Console Web Service", "sudo systemctl restart trading-paper-web.service && sleep 2 && "
             "curl -fsS http://127.0.0.1:8817/console/fit/summary >/dev/null && echo 'Healthy'"),
        )
        return "".join(
            f'<div class="snippet-row"><div><strong>{escape(title)}</strong><code>{escape(command)}</code></div>'
            f'<button class="fit-chip" type="button" data-copy-snippet aria-label="Copy {escape(title)} command">'
            'Copy command</button></div>'
            for title, command in snippets
        )

    @staticmethod
    def header_bar(title, badge, *, ask_scope=""):
        ask_btn = (
            f'<button class="tile-mini-btn" type="button" data-open-oracle="{escape(ask_scope)}" '
            f'style="border-color:var(--amber);color:var(--amber)">&#9672; ASK AI</button>'
            if ask_scope
            else ""
        )
        return (
            f'<div class="z-head"><strong>{escape(title)}</strong>'
            f'<div style="display:flex;align-items:center;gap:8px">{ask_btn}<span class="mono">{escape(badge)}</span></div></div>'
        )

    @staticmethod
    def render_console_oracle_panel(scope, presets):
        preset_btns = "".join(
            f'<button type="button" class="fit-chip" data-co-prompt="{escape(prompt)}">{escape(label)}</button>'
            for label, prompt in presets
        )
        return f"""
<section id="co-hud-{escape(scope)}" class="oracle-panel pane" data-co-scope="{escape(scope)}" aria-label="Ask Console Data">
  <div class="oracle-hud-head">
    <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
      <span class="oracle-eye" data-co-eye></span>
      <strong class="caps" style="color:var(--ink);letter-spacing:.09em">M.U.T.H.U.R. // ASK {escape(scope.upper())}</strong>
      <span class="caps mono" data-co-pick-meta>ALL VISIBLE</span>
    </div>
    <div style="display:flex;align-items:center;gap:6px">
      <span class="caps mono" data-co-engine>BUILT-IN SUMMARY</span>
      <button class="tile-mini-btn" type="button" data-co-clear style="display:none">CLEAR CHECKED</button>
      <button class="tile-mini-btn" type="button" data-co-close>CLOSE &times;</button>
    </div>
  </div>
  <form class="oracle-cmd-row" data-co-form>
    <span class="mono" style="color:var(--amber);font-weight:700">&gt;</span>
    <input data-co-input maxlength="500" placeholder="Ask a plain question about this view...">
    <button class="os-btn primary" type="submit" style="width:auto;padding:5px 12px">ASK &#9656;</button>
  </form>
  <div class="fit-toolbar">{preset_btns}</div>
  <div class="oracle-out" data-co-out>
    <div class="oracle-signal">Ready to summarize this view in plain English.</div>
  </div>
</section>"""

    @staticmethod
    def kpi_strip(strip_id):
        return f'<div id="{escape(strip_id)}" class="k4 mono"></div>'

    @staticmethod
    def table_pane(title, meta_text, table_id, *, meta_id="", tall=False):
        meta_attr = f' id="{escape(meta_id)}"' if meta_id else ""
        scroll_cls = "scroll-tall" if tall else "scroll"
        return (
            f'<div class="pane">'
            f'<div class="pane-t"><span class="caps">{escape(title)}</span>'
            f'<span{meta_attr} class="caps mono">{escape(meta_text)}</span></div>'
            f'<div class="{scroll_cls}"><table class="mono" id="{escape(table_id)}"></table></div>'
            f'</div>'
        )

    @staticmethod
    def chart_pane(title, svg_id, *, meta_id="", meta_text="", viewbox="0 0 640 190"):
        meta_attr = f' id="{escape(meta_id)}"' if meta_id else ""
        return (
            f'<div class="pane">'
            f'<div class="pane-t"><span class="caps">{escape(title)}</span>'
            f'<span{meta_attr} class="caps mono">{escape(meta_text)}</span></div>'
            f'<svg id="{escape(svg_id)}" class="chart-lg" viewBox="{escape(viewbox)}" preserveAspectRatio="none"></svg>'
            f'</div>'
        )

    def render_rail(self):
        return """
<aside class="os-rail">
  <div class="rail-top">
    <div class="rail-brand">
      <h1 id="os-brand" title="Return to OS Home (H)">YM // Console</h1>
      <div id="sys-pill" class="status-pill mono ok">SYSTEM OK · 0 ISSUES</div>
    </div>

    <div class="rail-sec">
      <span class="caps">Pages</span>
      <nav class="os-tabs" id="os-tabs" role="tablist">
        <button class="tab-btn active" data-tab="home"><span>Home Grid</span><span class="caps">[1]</span></button>
        <div class="nav-drop" id="trading-drop">
          <button class="tab-btn" id="trading-drop-btn" type="button" aria-expanded="false"><span>Trading</span><span class="caps">&#9662;</span></button>
          <div class="nav-menu" id="trading-drop-menu" role="menu">
            <button class="nav-item" data-tab="trading" type="button"><span>Trading Bot</span><span class="caps">[2]</span></button>
            <button class="nav-item" data-tab="lab" type="button"><span>Strategy Tests</span><span class="caps">[3]</span></button>
            <button class="nav-item" data-tab="research" type="button"><span>Filings &amp; News</span><span class="caps">[4]</span></button>
            <button class="nav-item" data-tab="ops" type="button"><span>System Health</span><span class="caps">[5]</span></button>
            <a class="nav-item" href="/eod" target="_blank"><span>Evening Brief</span><span class="caps">/EOD</span></a>
          </div>
        </div>
        <button class="tab-btn" data-tab="fit-dash"><span>Fit Dash</span><span class="caps">[6]</span></button>
      </nav>
    </div>

    <div class="rail-sec">
      <span class="caps">Home Filter</span>
      <div class="cat-grid" id="cat-bar">
        <button class="cat-btn active span-2" data-cat="all">ALL TILES</button>
        <button class="cat-btn" data-cat="app">APPS</button>
        <button class="cat-btn" data-cat="server">SERVERS</button>
        <button class="cat-btn" data-cat="device">DEVICES</button>
        <button class="cat-btn" data-cat="network">NETWORK</button>
        <button class="cat-btn" data-cat="service">SERVICES</button>
        <button class="cat-btn" data-cat="custom">CUSTOM</button>
      </div>
      <button class="os-btn primary" id="add-tile-btn" style="margin-top:4px">+ ADD TILE</button>
    </div>
  </div>

  <div class="rail-foot">
    <div class="pager-group" aria-label="Kindle Page Turn">
      <button id="prev-page-btn" title="Previous Page ([ or Left Arrow)">&larr;</button>
      <span id="page-indicator">PAGE 1 / 6</span>
      <button id="next-page-btn" title="Next Page (] or Right Arrow)">&rarr;</button>
    </div>
    <div style="display:flex;gap:6px">
      <button class="os-btn" id="fs-btn" title="Toggle Fullscreen (F)" style="flex:1;justify-content:center">FULLSCREEN</button>
      <button class="os-btn" id="lock-btn" title="Lock Console Session" style="display:none;justify-content:center">LOCK</button>
    </div>
    <div id="rail-meta" class="caps mono" style="text-align:center"></div>
  </div>
</aside>"""

    def render_home_view(self):
        oracle_html = self.render_console_oracle_panel("home", [
            ("DAILY SUMMARY", "Give me a plain-English summary of my whole console today."),
            ("FIT & RECOVERY", "How are my workouts, sleep, and recovery looking for my goals?"),
            ("BOT & MARKETS", "How is the fake-money trading bot doing and when does the market open?"),
            ("ANY ISSUES?", "Are there any server warnings, stale feeds, or problems I should check?"),
        ])
        return f"""
<main id="view-home" class="view active">
  <div id="jarvis-banner">
  <div class="home-strip">
    <div style="display:flex;align-items:center;gap:8px;min-width:0">
      <span class="oracle-eye"></span>
      <span id="home-brief-headline" class="caps mono" style="color:var(--ink)">Checking decisions…</span>
    </div>
    <div class="fit-toolbar">
      <button id="home-brief-btn" aria-controls="home-brief-panel" aria-expanded="true" class="tile-mini-btn" type="button" style="border-color:var(--amber);color:var(--amber)">BRIEFING &#9662;</button>
      <button data-open-oracle="home" class="tile-mini-btn" type="button">&#9672; ASK AI</button>
      <a href="/fit" class="tile-mini-btn" style="text-decoration:none">OPEN /FIT</a>
    </div>
  </div>
  <div id="home-brief-panel" class="brief-bar open" role="region" aria-label="Who Needs Me">
    <div style="display:flex;justify-content:space-between;align-items:center;gap:8px">
      <strong class="caps" style="color:var(--amber)">WHO NEEDS ME</strong>
      <div style="display:flex;gap:6px">
        <button id="home-brief-refresh" class="tile-mini-btn" type="button">REFRESH</button>
        <button id="home-brief-close" class="tile-mini-btn" type="button">HIDE &times;</button>
      </div>
    </div>
    <div id="home-brief-body" aria-live="polite" style="color:var(--dim)">Loading briefing...</div>
  </div>
  </div>
  <div class="home-strip">
    <div class="focus-controls">
      <button class="fit-chip" id="focus-toggle" type="button" aria-pressed="false" aria-describedby="focus-status" disabled>Focus Mode</button>
      <span class="caps mono" id="focus-status" role="status">Syncing…</span>
    </div>
  </div>
  {oracle_html}
  <div id="tile-grid" class="tile-grid"></div>
</main>"""

    def render_trading_view(self):
        oracle_html = self.render_console_oracle_panel("trading", [
            ("BOT VS CASH", "How is the fake-money bot doing compared to untouched cash and just holding SPY?"),
            ("NEXT MOVE", "What is the bot's next scheduled move and why?"),
            ("RECENT TRADES", "Summarize the completed trades and fees so far."),
        ])
        return f"""
<section id="view-trading" class="view">
  <div class="view-single">
    {self.header_bar("01 / Paper Trading Bot & 4-Fund Mix Test", "FAKE MONEY · NO BORROWING", ask_scope="trading")}
    {oracle_html}
    {self.kpi_strip("t1-kpis")}
    <div class="pane">
      <div class="pane-t"><span class="caps">Bot Account (Green/Red) vs. Just Holding SPY (Gray) vs. Untouched Cash (Dashed)</span><span id="t1-curve-meta" class="caps mono"></span></div>
      <svg id="t1-eq-svg" class="chart-lg" viewBox="0 0 640 190" preserveAspectRatio="none"></svg>
      <div id="t1-eq-readout" class="fit-readout">Hover or tap chart to inspect daily account values</div>
    </div>
    <div class="split-even">
      <div class="pane">
        <div class="pane-t"><span class="caps">Test Accounts &amp; Next Market-Open Trade</span><span class="caps mono">SPY TEST</span></div>
        <div class="scroll-tall"><table class="mono" id="t1-books"></table></div>
      </div>
      <div class="pane">
        <div class="pane-t"><span class="caps">4-Fund Mix Test (SPY, IWM, EFA, VWO)</span><span id="t1-cohort-meta" class="caps mono"></span></div>
        <div class="tbl-tools"><input id="t1-cohort-search" placeholder="Filter funds..."><span id="t1-cohort-cnt" class="caps mono"></span></div>
        <div class="scroll-tall"><table class="mono" id="t1-cohort"></table></div>
      </div>
    </div>
    <div class="pane">
      <div class="pane-t"><span class="caps">Completed Bot Trades</span><span id="t1-fills-meta" class="caps mono"></span></div>
      <div class="tbl-tools"><input id="t1-fills-search" placeholder="Filter trades by date, account, action..."><span id="t1-fills-cnt" class="caps mono"></span></div>
      <div class="scroll"><table class="mono" id="t1-fills"></table></div>
    </div>
  </div>
</section>"""

    def render_lab_view(self):
        oracle_html = self.render_console_oracle_panel("lab", [
            ("WINNERS & LOSERS", "Which tested strategy ideas beat holding SPY after fees and which lost?"),
            ("SAFEST IDEA", "Which test had the smallest dip while still beating cash?"),
            ("SHOULD WE SWITCH?", "Are any tested ideas strong enough to beat simple buy-and-hold?"),
        ])
        return f"""
<section id="view-lab" class="view">
  <div class="view-single">
    {self.header_bar("02 / Strategy Testing & Past Simulations", "HISTORICAL BACKTESTS", ask_scope="lab")}
    {oracle_html}
    {self.kpi_strip("t2-kpis")}
    <div class="pane">
      <div class="pane-t"><span class="caps">Profit/Loss vs. Just Holding (after 0.03% fee per trade)</span><span class="caps mono">ALL TESTS SHOWN</span></div>
      <svg id="t2-lab-svg" class="chart-lg" viewBox="0 0 640 190" preserveAspectRatio="none"></svg>
      <div id="t2-lab-readout" class="fit-readout">Hover or tap any bar to inspect test profit, dip, and pass status</div>
    </div>
    <div class="pane">
      <div class="pane-t"><span class="caps">All Tested Ideas</span><span class="caps mono">WINNERS &amp; LOSERS</span></div>
      <div class="tbl-tools">
        <input id="t2-search" placeholder="Filter test ID or group...">
        <button type="button" class="fit-chip" data-t2-chip="passed">PASSED ONLY</button>
        <span id="t2-cnt" class="caps mono"></span>
      </div>
      <div class="scroll-tall"><table class="mono" id="t2-tbl"></table></div>
    </div>
  </div>
</section>"""

    def render_research_view(self):
        oracle_html = self.render_console_oracle_panel("research", [
            ("WHAT'S NEW?", "Summarize the latest SEC filings, stock headlines, and AI takeaways."),
            ("BULLISH VS BEARISH", "Which stocks have bullish or bearish signals right now?"),
            ("FEED HEALTH", "Are all news and SEC data feeds updating on time?"),
        ])
        return f"""
<section id="view-research" class="view">
  <div class="view-single">
    {self.header_bar("03 / Company Filings, Stock News & Takeaways", "UPDATED EVERY 2 HOURS", ask_scope="research")}
    {oracle_html}
    {self.kpi_strip("t3-kpis")}
    <div class="split-even">
      <div class="pane">
        <div class="pane-t"><span class="caps">Latest SEC Company Filings (15)</span><span class="caps mono">OFFICIAL</span></div>
        <div class="tbl-tools"><input id="t3-edgar-search" placeholder="Filter by stock, form, detail..."><span id="t3-edgar-cnt" class="caps mono"></span></div>
        <div class="scroll-tall"><table class="mono" id="t3-edgar"></table></div>
      </div>
      <div class="pane">
        <div class="pane-t"><span class="caps">Latest Stock Headlines (15)</span><span class="caps mono">NEWS WIRE</span></div>
        <div class="tbl-tools"><input id="t3-news-search" placeholder="Filter headlines or ticker..."><span id="t3-news-cnt" class="caps mono"></span></div>
        <div class="scroll-tall"><table class="mono" id="t3-news"></table></div>
      </div>
    </div>
    <div class="pane">
      <div class="pane-t"><span class="caps">Zyte Catalyst Feed</span><span class="caps mono" id="zyte-status"></span></div>
      <div id="zyte-catalysts"></div>
    </div>
    <div class="pane">
      <div class="pane-t"><span class="caps">Public Data Feeds</span><span class="caps mono">HEALTH</span></div>
      <div class="scroll"><table class="mono" id="t3-feeds"></table></div>
    </div>
    <div class="pane">
      <div class="pane-t"><span class="caps">News &amp; Filing Takeaways (Positive / Negative / Neutral)</span><span id="t3-sig-meta" class="caps mono"></span></div>
      <div class="tbl-tools"><input id="t3-sig-search" placeholder="Filter by stock, topic, takeaway..."><span id="t3-sig-cnt" class="caps mono"></span></div>
      <div class="scroll"><table class="mono" id="t3-signals"></table></div>
    </div>
  </div>
</section>"""

    def render_ops_view(self):
        oracle_html = self.render_console_oracle_panel("ops", [
            ("IS EVERYTHING OK?", "Are there any warnings, waiting orders, or server resource issues right now?"),
            ("SERVER CHECK", "How are Azure VM memory, CPU load, disk space, and timers doing?"),
        ])
        return f"""
<section id="view-ops" class="view">
  <div class="view-single">
    {self.header_bar("04 / System Health, Schedules & Connected Apps", "PRIVATE SERVER", ask_scope="ops")}
    {oracle_html}
    {self.kpi_strip("t4-kpis")}
    <div class="pane">
      <div class="pane-t"><span class="caps">Cloud Stack</span></div>
      <ul class="cloud-stack" id="t4-cloud-stack"></ul>
    </div>
    <div class="split-even">
      {self.table_pane("Active Warnings & Errors", "LIVE CHECK", "t4-alerts", tall=True)}
      <div class="pane">
        <div class="pane-t"><span class="caps">Registered OS Tiles &amp; Services</span><span class="caps mono">SQLITE STORE</span></div>
        <div class="tbl-tools"><input id="t4-tiles-search" placeholder="Filter tiles by name, category, status..."><span id="t4-tiles-cnt" class="caps mono"></span></div>
        <div class="scroll-tall"><table class="mono" id="t4-tiles"></table></div>
      </div>
    </div>
    <div class="pane">
      <div class="pane-t"><span class="caps">Device Fleet</span><span class="caps mono" id="fleet-status"></span></div>
      <div class="fit-toolbar" role="group" aria-label="Filter device fleet" style="margin-bottom:8px">
        <button class="fit-chip active" type="button" data-fleet-filter="all" aria-pressed="true">All</button>
        <button class="fit-chip" type="button" data-fleet-filter="windows" aria-pressed="false">Windows</button>
        <button class="fit-chip" type="button" data-fleet-filter="ios" aria-pressed="false">iPhone</button>
        <button class="fit-chip" type="button" data-fleet-filter="server" aria-pressed="false">Ubuntu Server</button>
      </div>
      <div class="fleet-grid" id="fleet-cards"></div>
    </div>
    <div class="pane">
      <div class="pane-t"><span class="caps">Termius Commands</span><span class="caps mono" id="snippet-status" role="status"></span></div>
      {self.render_termius_snippets()}
    </div>
    <div class="pane">
      <div class="pane-t"><span class="caps">Device Diagnostics</span><span class="caps mono" id="t4-fleet-meta">TAILSCALE HEARTBEAT</span></div>
      <div class="scroll-tall"><table class="mono" id="t4-fleet"></table></div>
    </div>
    <div class="pane">
      <div class="pane-t"><span class="caps">Direct Diagnostic Pages</span><span class="caps mono">ADVANCED</span></div>
      <div class="raw-links mono">
        <a href="/eod" target="_blank">/eod (Evening Brief)</a>
        <a href="/fit" target="_blank">/fit (Mobile Fit Dash)</a>
        <a href="/summary" target="_blank">/summary (Live Data JSON)</a>
        <a href="/console/state" target="_blank">/console/state (OS Store JSON)</a>
        <a href="/console/briefing" target="_blank">/console/briefing (Morning Brief JSON)</a>
        <a href="/health" target="_blank">/health</a>
        <a href="/ops" target="_blank">/ops</a>
        <a href="/forward-iex" target="_blank">/forward-iex</a>
        <a href="/cohorts" target="_blank">/cohorts</a>
        <a href="/lab" target="_blank">/lab</a>
        <a href="/research" target="_blank">/research</a>
      </div>
    </div>
  </div>
</section>"""

    def render_app_slot_view(self, page_id, header_title, badge, summary, checklist):
        items = "".join(f"<tr><td>{escape(row[0])}</td><td>{escape(row[1])}</td></tr>" for row in checklist)
        return f"""
<section id="view-{escape(page_id)}" class="view">
  <div class="view-single">
    {self.header_bar(header_title, badge)}
    <div class="pane">
      <div class="pane-t"><span class="caps">Embedded App Slot</span><span class="caps mono">READY FOR INTEGRATION</span></div>
      <p style="margin:4px 0 12px;color:var(--dim)">{escape(summary)}</p>
      <table class="mono">
        <thead><tr><th>Component</th><th>State</th></tr></thead>
        <tbody>{items}</tbody>
      </table>
    </div>
  </div>
</section>"""

    def render_fit_view(self):
        return f"""
<section id="view-fit-dash" class="view">
  <div class="view-single">
    {self.header_bar("05 / Fit Dashboard, Biometrics & Training Log", "WHOOP · BODY METRICS · TARGETS")}
    <div class="fit-cmd-bar">
      <div style="display:flex;align-items:center;gap:8px;min-width:0">
        <span class="oracle-eye" id="fit-top-eye"></span>
        <span id="fit-cmd-summary" class="caps mono" style="color:var(--dim)">READY · LOG A WORKOUT, WEIGH-IN, OR ASK A QUESTION</span>
      </div>
      <div class="fit-toolbar">
        <button id="fit-open-entry-btn" class="os-btn primary" type="button" style="width:auto;padding:6px 12px">+ ADD WORKOUT</button>
        <button id="fit-open-weight-btn" class="os-btn" type="button" style="width:auto;padding:6px 11px">+ LOG WEIGHT</button>
        <button id="fit-open-parse-btn" class="os-btn" type="button" style="width:auto;padding:6px 11px;border-color:var(--amber);color:var(--amber)">QUICK PARSE / PHOTO</button>
        <button id="fit-open-goals-btn" class="os-btn" type="button" style="width:auto;padding:6px 11px">GOALS</button>
        <button id="fit-oracle-open-btn" class="os-btn" type="button" style="width:auto;padding:6px 11px;border-color:var(--amber);color:var(--ink)">&#9672; ASK AI</button>
        <button id="fit-import-open-btn" class="os-btn" type="button" style="width:auto;padding:6px 11px">IMPORT ZIP/CSV</button>
        <a id="fit-export-btn" class="os-btn" href="/console/fit/export" download="ym-fit-logs.csv" style="width:auto;padding:6px 11px">EXPORT CSV</a>
      </div>
    </div>
    {self.kpi_strip("t5-kpis")}
    {self.kpi_strip("t5-bio-kpis")}
    <div class="fit-scope-bar">
      <div class="fit-toolbar">
        <span class="caps mono">Window</span>
        <div class="fit-seg" id="fit-date-presets" role="group" aria-label="Date Preset">
          <button type="button" data-range="7">7D</button>
          <button type="button" class="active" data-range="30">30D</button>
          <button type="button" data-range="90">90D</button>
          <button type="button" data-range="ytd">YTD</button>
          <button type="button" data-range="all">ALL</button>
        </div>
        <input id="fit-from" type="date" class="fit-input-sm" title="Start date">
        <span class="caps mono">TO</span>
        <input id="fit-to" type="date" class="fit-input-sm" title="End date">
      </div>
      <div class="fit-toolbar" id="fit-quick-chips">
        <button type="button" class="fit-chip" data-qchip="has_weight">WEIGHTS</button>
        <button type="button" class="fit-chip" data-qchip="has_sleep">SLEEP</button>
        <button type="button" class="fit-chip" data-qchip="whoop">WHOOP DAYS</button>
        <button type="button" class="fit-chip" data-qchip="strength">STRENGTH</button>
        <button type="button" class="fit-chip" data-qchip="workout">WORKOUTS</button>
        <button type="button" id="fit-reset-all-btn" class="tile-mini-btn">RESET ALL</button>
      </div>
    </div>
    <div id="fit-active-bar" class="fit-active-bar"></div>
    {self.render_fit_oracle_panel()}

    <div class="fit-bento">
      <div class="pane fit-col-8">
        <div class="pane-t" style="flex-wrap:wrap;gap:6px">
          <span id="t5-rec-title" class="caps">WHOOP Biometrics &amp; Strain</span>
          <div class="fit-toolbar">
            <div class="fit-seg" id="fit-rec-metric-seg" role="group" aria-label="Biometric Series">
              <button type="button" class="active" data-rec-metric="recovery">REC %</button>
              <button type="button" data-rec-metric="hrv">HRV</button>
              <button type="button" data-rec-metric="rhr">RHR</button>
              <button type="button" data-rec-metric="sleep">SLEEP</button>
            </div>
            <button id="fit-rec-strain-btn" class="fit-chip active" type="button">STRAIN LINE</button>
            <span id="t5-recovery-meta" class="caps mono">LAST 30 DAYS</span>
          </div>
        </div>
        <svg id="t5-recovery-svg" class="chart-lg" viewBox="0 0 800 190" preserveAspectRatio="none"></svg>
        <div id="t5-recovery-readout" class="fit-readout">Hover or tap any day to inspect biometrics &amp; isolate date in log</div>
      </div>

      <div class="pane fit-col-4">
        <div class="pane-t" style="flex-wrap:wrap;gap:6px">
          <span id="fit-cat-title" class="caps">Category Mix</span>
          <div class="fit-toolbar">
            <div class="fit-seg" id="fit-cat-sort-seg" role="group" aria-label="Sort Category">
              <button type="button" class="active" data-cat-sort="minutes">TIME</button>
              <button type="button" data-cat-sort="sessions">COUNT</button>
              <button type="button" data-cat-sort="name">NAME</button>
            </div>
            <span id="fit-mix-meta" class="caps mono">0 MIN TOTAL</span>
          </div>
        </div>
        <div id="t5-category-mix" class="fit-meter-list mono" style="flex:1;align-content:start"></div>
        <div class="caps mono" style="margin-top:8px;padding-top:6px;border-top:1px solid var(--rule);color:var(--dim)">Click any bar to cross-filter activities, charts &amp; log</div>
      </div>

      <div class="fit-col-7">
        <div class="pane">
          <div class="pane-t" style="flex-wrap:wrap;gap:6px">
            <span class="caps">Weight Trend &amp; 7-Day Rolling Avg (lbs)</span>
            <div class="fit-toolbar">
              <div class="fit-seg" id="fit-wt-scope-seg" role="group" aria-label="Weight Date Scope">
                <button type="button" class="active" data-wt-scope="all">ALL DATES</button>
                <button type="button" data-wt-scope="scope">IN WINDOW</button>
              </div>
              <button id="fit-wt-roll-btn" class="fit-chip active" type="button">7D AVG</button>
              <span id="t5-weight-meta" class="caps mono">LOG WEIGH-INS</span>
            </div>
          </div>
          <svg id="t5-weight-svg" class="chart-md" viewBox="0 0 700 158" preserveAspectRatio="none"></svg>
          <div id="t5-weight-readout" class="fit-readout">Hover or tap any weigh-in dot to view date, note &amp; quick-edit</div>
        </div>
        <div class="pane">
          <div class="pane-t" style="flex-wrap:wrap;gap:6px">
            <span id="t5-min-title" class="caps">Weekly Active Volume vs Target</span>
            <div class="fit-toolbar">
              <div class="fit-seg" id="fit-wk-span-seg" role="group" aria-label="Week Span">
                <button type="button" class="active" data-wk-span="8">8W</button>
                <button type="button" data-wk-span="16">16W</button>
                <button type="button" data-wk-span="26">26W</button>
              </div>
              <div class="fit-seg" id="fit-wk-metric-seg" role="group" aria-label="Weekly Metric">
                <button type="button" class="active" data-wk-metric="minutes">MIN</button>
                <button type="button" data-wk-metric="workouts">SESSIONS</button>
              </div>
              <span id="t5-minutes-meta" class="caps mono">GOAL: 150 MIN</span>
              <button id="fit-min-goal-btn" class="tile-mini-btn" type="button">TARGET</button>
            </div>
          </div>
          <svg id="t5-minutes-svg" class="chart-md" viewBox="0 0 700 158" preserveAspectRatio="none"></svg>
          <div id="t5-minutes-readout" class="fit-readout">Hover or tap any week bar to inspect volume &amp; filter that week</div>
        </div>
      </div>

      <div class="pane fit-col-5">
        <div class="pane-t" style="flex-wrap:wrap;gap:6px;margin-bottom:4px">
          <span id="fit-act-title" class="caps">Activity Breakdown</span>
          <div class="fit-toolbar">
            <div class="fit-seg" id="fit-act-mode-seg" role="group" aria-label="Activity View Mode">
              <button type="button" class="active" data-act-mode="ranked">RANKED</button>
              <button type="button" data-act-mode="grouped">BY CAT</button>
            </div>
            <div class="fit-seg" id="fit-act-sort-seg" role="group" aria-label="Sort Activity">
              <button type="button" class="active" data-act-sort="minutes">TIME&#9662;</button>
              <button type="button" data-act-sort="sessions">CNT</button>
              <button type="button" data-act-sort="pct">%</button>
              <button type="button" data-act-sort="activity">NAME</button>
            </div>
          </div>
        </div>
        <input id="fit-act-search" class="fit-input-sm" placeholder="Filter activities (e.g. Soccer, Weightlifting)..." style="width:100%;margin-top:2px">
        <div id="fit-act-pills" class="fit-pill-bar"></div>
        <div id="t5-activity-mix" class="fit-act-scroll mono"></div>
      </div>

      <div class="pane fit-col-12">
        <div class="pane-t" style="flex-wrap:wrap;gap:8px">
          <div>
            <span class="caps">Workout &amp; Biometrics History</span>
            <span id="t5-logs-meta" class="caps mono" style="margin-left:8px;color:var(--amber)">0 SHOWN</span>
          </div>
          <div class="fit-toolbar">
            <input id="fit-search" class="fit-input-sm" placeholder="Filter activity, notes, date..." style="width:185px">
            <select id="fit-filter-cat" class="fit-input-sm">
              <option value="all">All Entries</option>
              <option value="workout">Workouts Only</option>
              <option value="metric">Body Metrics Only</option>
              <option value="sport">Sport</option>
              <option value="strength">Strength</option>
              <option value="cardio">Cardio</option>
              <option value="hiit">HIIT</option>
              <option value="mobility">Mobility</option>
              <option value="other">Other</option>
            </select>
            <select id="fit-filter-days" class="fit-input-sm">
              <option value="0">All Time / Scope</option>
              <option value="7">Last 7 Days</option>
              <option value="30">Last 30 Days</option>
              <option value="90">Last 90 Days</option>
            </select>
            <button id="fit-show-all-btn" class="tile-mini-btn" type="button">SHOW ALL</button>
            <button id="fit-export-view-btn" class="tile-mini-btn" type="button">EXPORT VIEW CSV</button>
          </div>
        </div>
        <div class="scroll-tall"><table class="mono" id="t5-logs"></table></div>
      </div>
    </div>
  </div>
</section>"""

    def render_bet_view(self):
        return f"""
<section id="view-bet-app" class="view">
  <div class="view-single">
    {self.header_bar("06 / Bet App & Live Scoreboard", "ESPN PUBLIC FEED")}
    {self.kpi_strip("t6-kpis")}
    <div class="pane" style="display:flex;justify-content:space-between;align-items:center;gap:10px">
      <div style="display:flex;gap:6px">
        <button class="os-btn primary" type="button" data-bet-league="nba">NBA</button>
        <button class="os-btn" type="button" data-bet-league="nfl">NFL</button>
      </div>
      <span class="caps mono">AUTO-SYNC · 1M</span>
    </div>
    {self.table_pane("Live & Upcoming Games / Lines", "", "t6-games", meta_id="t6-meta", tall=True)}
  </div>
</section>"""

    def render_modal(self):
        return """
<div id="tile-modal-backdrop" class="modal-backdrop" role="dialog" aria-modal="true">
  <div class="modal">
    <div class="z-head"><strong id="modal-heading">Add OS Tile</strong><span class="mono">CONSOLE SQLITE</span></div>
    <form id="tile-form" class="form-grid">
      <input type="hidden" id="f-tile-id">
      <div class="field"><label>Title</label><input id="f-title" required placeholder="e.g. Home NAS"></div>
      <div class="field"><label>Subtitle</label><input id="f-subtitle" placeholder="e.g. 192.168.1.50 · TrueNAS"></div>
      <div class="field"><label>Category</label>
        <select id="f-category">
          <option value="app">app</option>
          <option value="server">server</option>
          <option value="device">device</option>
          <option value="network">network</option>
          <option value="service">service</option>
          <option value="custom">custom</option>
        </select>
      </div>
      <div class="field"><label>Status</label>
        <select id="f-status">
          <option value="live">live</option>
          <option value="standby">standby</option>
          <option value="pending">pending</option>
          <option value="issue">issue</option>
          <option value="offline">offline</option>
        </select>
      </div>
      <div class="field"><label>Grid Shape</label>
        <select id="f-span">
          <option value="1x1">1x1 (Standard)</option>
          <option value="2x1">2x1 (Wide)</option>
          <option value="2x2">2x2 (Hero)</option>
        </select>
      </div>
      <div class="field"><label>Sort Order</label><input id="f-sort-order" type="number" value="150"></div>
      <div class="field"><label>Storage / Host</label><input id="f-storage" placeholder="e.g. Local Network"></div>
      <div class="field"><label>Schedule</label><input id="f-schedule" placeholder="e.g. Always On"></div>
      <div class="field"><label>Metric Label</label><input id="f-metric-label" placeholder="e.g. Uptime"></div>
      <div class="field"><label>Metric Value</label><input id="f-metric-value" placeholder="e.g. 99.9%"></div>
      <div class="field full"><label>Target Page (Optional)</label><input id="f-target-page" placeholder="e.g. trading, ops, fit-dash, or /eod"></div>
      <div class="field full"><label>Plain-English Notes</label><textarea id="f-detail" rows="2" placeholder="What this tile tracks..."></textarea></div>
      <div class="field full" style="flex-direction:row;align-items:center;gap:8px">
        <input id="f-pinned" type="checkbox" style="width:auto">
        <label for="f-pinned" style="margin:0">Pin tile to top of Home Grid</label>
      </div>
      <div class="field full modal-foot">
        <div style="display:flex;gap:8px">
          <button type="button" class="os-btn danger" id="modal-delete-btn" style="display:none">DELETE</button>
          <span id="modal-err" class="mono dn" style="font-size:11px"></span>
        </div>
        <div style="display:flex;gap:8px">
          <button type="button" class="os-btn" id="modal-cancel-btn">CANCEL</button>
          <button type="submit" class="os-btn primary">SAVE TILE</button>
        </div>
      </div>
    </form>
  </div>
</div>"""

    def render_fit_import_modal(self):
        return """
<div id="fit-entry-modal-backdrop" class="modal-backdrop" role="dialog" aria-modal="true">
  <div class="modal" style="max-width:680px">
    <div class="z-head">
      <strong id="fit-form-title">Log Workout or Biometrics</strong>
      <div class="fit-seg" id="fit-mode-seg" role="group" aria-label="Entry Mode">
        <button type="button" class="active" data-fit-mode="workout">WORKOUT</button>
        <button type="button" data-fit-mode="metric">WEIGH-IN</button>
        <button type="button" data-fit-mode="both">BOTH</button>
      </div>
    </div>
    <form id="fit-log-form" class="form-grid fit-4">
      <input type="hidden" id="fit-edit-id">
      <input type="hidden" id="fit-kind" value="workout">
      <div class="field"><label>Date</label><input id="fit-date" type="date" required></div>
      <div class="field fit-wk-only"><label>Category</label>
        <select id="fit-cat">
          <option value="sport">Sport</option>
          <option value="strength">Strength</option>
          <option value="cardio">Cardio</option>
          <option value="hiit">HIIT</option>
          <option value="mobility">Mobility</option>
          <option value="metrics">Body Metrics</option>
          <option value="other">Other</option>
        </select>
      </div>
      <div class="field span-2 fit-wk-only"><label>Activity / Exercise</label>
        <input id="fit-activity" list="fit-activity-presets" required placeholder="e.g. Soccer, Weightlifting, Basketball, 5K Run">
        <datalist id="fit-activity-presets">
          <option value="Weightlifting">
          <option value="Basketball">
          <option value="Soccer">
          <option value="Golf">
          <option value="Jiu Jitsu">
          <option value="Running">
          <option value="Walking">
          <option value="Cycling">
          <option value="Mobility / Yoga">
          <option value="Daily Check-In">
        </datalist>
      </div>
      <div class="field fit-wk-only"><label>Minutes</label><input id="fit-dur" type="number" inputmode="numeric" min="0" value="45"></div>
      <div class="field fit-wk-only"><label>Calories</label><input id="fit-cal" type="number" inputmode="numeric" min="0" value="0"></div>
      <div class="field fit-wk-only"><label>Sets</label><input id="fit-sets" type="number" inputmode="numeric" min="0" placeholder="Opt"></div>
      <div class="field fit-wk-only"><label>Reps</label><input id="fit-reps" type="number" inputmode="numeric" min="0" placeholder="Opt"></div>
      <div class="field fit-wk-only"><label>Load (lbs)</label><input id="fit-load" type="number" inputmode="decimal" step="0.5" min="0" placeholder="Opt"></div>
      <div class="field fit-wk-only"><label>Distance (mi)</label><input id="fit-dist" type="number" inputmode="decimal" step="0.01" min="0" placeholder="Opt"></div>
      <div class="field"><label>Weight (lbs)</label><input id="fit-wt" type="number" inputmode="decimal" step="0.1" min="40" placeholder="e.g. 153.2"></div>
      <div class="field"><label>Body Fat (%)</label><input id="fit-bf" type="number" inputmode="decimal" step="0.1" min="1" max="75" placeholder="Opt"></div>
      <div class="field"><label>Sleep (hrs)</label><input id="fit-sleep" type="number" inputmode="decimal" step="0.1" min="0" max="24" placeholder="Opt"></div>
      <div class="field"><label>Steps</label><input id="fit-steps" type="number" inputmode="numeric" min="0" placeholder="Opt"></div>
      <div class="field"><label>Recovery (%)</label><input id="fit-rec" type="number" inputmode="numeric" min="0" max="100" placeholder="Opt"></div>
      <div class="field"><label>HRV (ms)</label><input id="fit-hrv" type="number" inputmode="decimal" step="0.1" min="0" placeholder="Opt"></div>
      <div class="field"><label>Resting HR</label><input id="fit-rhr" type="number" inputmode="numeric" min="20" max="200" placeholder="Opt"></div>
      <div class="field"><label>Strain</label><input id="fit-strain" type="number" inputmode="decimal" step="0.1" min="0" max="25" placeholder="Opt"></div>
      <div class="field span-2"><label>Notes</label><input id="fit-notes" maxlength="240" placeholder="Fasted, morning lift, shoes, energy..."></div>
      <div class="field full modal-foot">
        <span id="fit-form-msg" class="mono" style="font-size:11px;color:var(--dim)">Ready</span>
        <div style="display:flex;gap:8px">
          <button type="button" class="os-btn" id="fit-cancel-edit-btn">CLOSE</button>
          <button id="fit-submit-btn" class="os-btn primary" type="submit">LOG ENTRY</button>
        </div>
      </div>
    </form>
  </div>
</div>

<div id="fit-goals-modal-backdrop" class="modal-backdrop" role="dialog" aria-modal="true">
  <div class="modal" style="max-width:600px">
    <div class="z-head"><strong>Weekly &amp; Recovery Targets</strong><span id="fit-goals-msg" class="mono">SQLITE TARGETS</span></div>
    <div id="fit-baseline-banner" class="mono" style="padding:8px 10px;border:1px solid var(--rule-hard);background:var(--cell);font-size:11px;color:var(--dim)"></div>
    <div class="fit-pill-bar">
      <button type="button" class="fit-pill" data-goal-preset="finals">FINALS CONSISTENCY (270m / 5x / 3 Str)</button>
      <button type="button" class="fit-pill" data-goal-preset="winter">WINTER BREAK BUILD (330m / 6x / 4 Str)</button>
      <button type="button" class="fit-pill" data-goal-preset="athletic">ATHLETIC PUSH (480m / 7x / 4 Str)</button>
      <button type="button" class="fit-pill" data-goal-preset="baseline">MY 90D BASELINE</button>
    </div>
    <form id="fit-goals-form" class="form-grid" style="gap:8px">
      <div class="field"><label>Weekly Active Min</label><input id="goal-wk-min" type="number" inputmode="numeric" min="10" max="3000" required></div>
      <div class="field"><label>Workouts / Week</label><input id="goal-wk-cnt" type="number" inputmode="numeric" min="1" max="28" required></div>
      <div class="field"><label>Strength Sessions / Wk</label><input id="goal-wk-str" type="number" inputmode="numeric" min="1" max="14" required></div>
      <div class="field"><label>Daily Sleep (hrs)</label><input id="goal-sleep" type="number" inputmode="decimal" step="0.05" min="1" max="16" required></div>
      <div class="field"><label>Target Bedtime (24h)</label><input id="goal-bedtime" type="time" value="00:00" required></div>
      <div class="field"><label>Daily Steps</label><input id="goal-steps" type="number" inputmode="numeric" min="500" max="100000" required></div>
      <div class="field full"><label>Target Weight (Optional — leave blank for trend only)</label><input id="goal-wt" type="number" inputmode="decimal" step="0.1" min="50" max="700" placeholder="Optional — trend only"></div>
      <div class="field full modal-foot">
        <span class="mono" style="font-size:10.5px;color:var(--dim)">Strength + sleep consistency without calorie counting</span>
        <div style="display:flex;gap:8px">
          <button type="button" class="os-btn" id="fit-goals-close-btn">CLOSE</button>
          <button class="os-btn primary" type="submit">SAVE TARGETS</button>
        </div>
      </div>
    </form>
  </div>
</div>

<div id="fit-import-modal-backdrop" class="modal-backdrop" role="dialog" aria-modal="true">
  <div class="modal" style="max-width:620px">
    <div class="z-head"><strong>Import Workouts &amp; Health Exports</strong><span class="mono">WHOOP ZIP/CSV · APPLE HEALTH</span></div>
    <form id="fit-import-form" class="form-grid">
      <div class="field"><label>Format</label>
        <select id="fit-import-format">
          <option value="auto">Auto-Detect (CSV / JSON / XML)</option>
          <option value="whoop">WHOOP CSV (Workouts / Cycles / Sleeps)</option>
          <option value="whoop_zip">WHOOP Export (.zip)</option>
          <option value="csv">CSV</option>
          <option value="json">JSON</option>
          <option value="apple_health">Apple Health Export (XML / JSON)</option>
        </select>
      </div>
      <div class="field"><label>Choose Local File (.zip / .csv / .json / .xml)</label>
        <input id="fit-import-file" type="file" accept=".zip,.csv,.json,.xml,.txt">
      </div>
      <div class="field full">
        <label>Or Paste CSV / JSON / Apple Health XML</label>
        <textarea id="fit-import-text" rows="8" placeholder="log_date,activity,category,duration_min,calories,weight_lbs,sleep_hours,steps&#10;2026-12-05,Weightlifting,strength,45,320,153.2,7.75,8500"></textarea>
      </div>
      <div class="field full modal-foot">
        <span id="fit-import-msg" class="mono" style="font-size:11px;color:var(--dim)">Duplicates are automatically skipped.</span>
        <div style="display:flex;gap:8px">
          <button type="button" class="os-btn" id="fit-import-cancel-btn">CLOSE</button>
          <button type="submit" class="os-btn primary">IMPORT ENTRIES</button>
        </div>
      </div>
    </form>
  </div>
</div>"""

    def render_fit_oracle_panel(self):
        return """
<section id="fit-oracle-hud" class="oracle-panel pane" aria-label="Fit Data Assistant">
  <div class="oracle-hud-head">
    <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
      <span id="fit-oracle-eye" class="oracle-eye"></span>
      <strong class="caps" style="color:var(--ink);letter-spacing:.09em">M.U.T.H.U.R. // ASK YOUR DATA</strong>
      <div class="fit-seg" id="fit-oracle-scope-seg" role="group" aria-label="Entries to Check">
        <button type="button" class="active" data-oracle-scope="top12">LAST 12</button>
        <button type="button" data-oracle-scope="view" id="fit-oracle-view-pill">FILTERED</button>
        <button type="button" data-oracle-scope="picked" id="fit-oracle-pick-pill">CHECKED (0)</button>
        <button type="button" data-oracle-scope="all" id="fit-oracle-all-pill">ALL DATA</button>
      </div>
      <button id="fit-oracle-snip-btn" class="fit-tag-btn" type="button" style="display:none"></button>
    </div>
    <div style="display:flex;align-items:center;gap:6px">
      <span id="fit-oracle-engine" class="caps mono">BASIC SUMMARY MODE</span>
      <button id="fit-oracle-close-btn" class="tile-mini-btn" type="button">CLOSE &times;</button>
    </div>
  </div>
  <form id="fit-oracle-form" class="oracle-cmd-row">
    <span class="mono" style="color:var(--amber);font-weight:700">&gt;</span>
    <input id="fit-oracle-input" maxlength="500" placeholder="Ask a plain question (e.g. Am I improving?, Does exercise help my recovery?)...">
    <button id="fit-oracle-send" class="os-btn primary" type="submit" style="width:auto;padding:5px 12px">ASK &#9656;</button>
  </form>
  <div class="fit-toolbar" id="fit-oracle-presets">
    <button type="button" class="fit-chip" data-oracle-prompt="Am I staying consistent and getting stronger across these workouts?">AM I IMPROVING?</button>
    <button type="button" class="fit-chip" data-oracle-prompt="How does my sleep and recovery affect how hard I train here?">SLEEP &amp; RECOVERY</button>
    <button type="button" class="fit-chip" data-oracle-prompt="Does more exercise lead to better recovery, resting heart rate, and overall physical health?">DOES EXERCISE HELP?</button>
    <button type="button" class="fit-chip" data-oracle-prompt="Compare my hardest workout vs my easiest workout here.">HARDEST VS EASIEST</button>
    <button type="button" class="fit-chip" data-oracle-prompt="How are my weight and bedtime trending right now?">WEIGHT &amp; BEDTIME</button>
    <button type="button" class="fit-chip" data-oracle-prompt="What should I focus on for my next workout to hit my Finals &amp; Break goals?">WHAT NEXT?</button>
    <button id="fit-oracle-clear-lock" class="tile-mini-btn" type="button" style="margin-left:auto;display:none">CLEAR CHECKED</button>
  </div>
  <div id="fit-oracle-out" class="oracle-out">
    <div class="oracle-signal">Ready to summarize your data.</div>
    <div style="color:var(--dim);font-size:10.5px">Use the filters above (or tap [+] on rows in the table below), choose how much data to check, then tap a quick question or type your own.</div>
  </div>
</section>"""

    def build(self, initial_report, console_state, default_page="home"):
        embedded_report = json.dumps(initial_report).replace("</", "<\\/")
        embedded_console = json.dumps(console_state).replace("</", "<\\/")
        embedded_default_page = json.dumps(default_page).replace("</", "<\\/")
        body_class = ' class="focus-mode"' if (console_state.get("focus") or {}).get("enabled") else ""
        fit_view = self.render_fit_view()

        return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black">
<meta name="apple-mobile-web-app-title" content="YM // Fit">
<meta name="theme-color" content="#000000">
<title>YM // Console</title>
<style>{VignelliTheme.CSS}</style>
</head>
<body{body_class}>
<div class="os-shell">
  {self.render_rail()}
  <div class="os-main">
    <div id="ticker" class="ticker mono"></div>
    {self.render_home_view()}
    {self.render_trading_view()}
    {self.render_lab_view()}
    {self.render_research_view()}
    {self.render_ops_view()}
    {fit_view}
  </div>
</div>
{self.render_modal()}
{self.render_fit_import_modal()}
<div id="fit-parse-modal-backdrop" class="modal-backdrop" role="dialog" aria-modal="true">
  <div class="modal" style="max-width:560px">
    <div class="z-head"><strong>Quick Log from Note or Photo</strong><span class="mono">AUTO-EXTRACT</span></div>
    <form id="fit-parse-form" class="form-grid">
      <div class="field full">
        <label>Messy Workout / Weight Note</label>
        <textarea id="fit-parse-text" rows="3" placeholder="e.g. 45 min upper body, bench 185x5, weighed 153.4"></textarea>
      </div>
      <div class="field full">
        <label>Optional Scale or Whiteboard Photo (Gemini Vision)</label>
        <input id="fit-parse-file" type="file" accept="image/*" capture="environment">
      </div>
      <div class="field full modal-foot">
        <span id="fit-parse-err" class="mono dn" style="font-size:11px"></span>
        <div style="display:flex;gap:8px">
          <button type="button" class="os-btn" id="fit-parse-cancel">CANCEL</button>
          <button type="submit" class="os-btn primary" id="fit-parse-submit">EXTRACT &amp; REVIEW</button>
        </div>
      </div>
    </form>
  </div>
</div>

<script>
const INITIAL_REPORT = {embedded_report};
const INITIAL_CONSOLE = {embedded_console};
const DEFAULT_PAGE = {embedded_default_page};
const ARM_LABELS = {{strategy: "Bot Account", cash: "Untouched Cash", buy_hold: "Just Holding SPY"}};
const CAMP_LABELS = {{
  "sip-baseline-2026q4": "4-Fund Baseline",
  "ai-edgar-ablation-2026q4": "15-Stock AI Test"
}};
const DEFAULT_SPANS = {{"trading-bot": "2x2", "strategy-tests": "2x1"}};

class Formatters {{
  static usd(cents) {{
    return (cents < 0 ? "-$" : "$") + (Math.abs(cents) / 100).toFixed(2);
  }}
  static esc(value) {{
    return String(value ?? "").replace(/[&<>"]/g, ch => ({{"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}}[ch]));
  }}
  static webUrl(value) {{
    try {{
      const url = new URL(value);
      if (["https:", "http:"].includes(url.protocol) && !url.username && !url.password) return url.href;
    }} catch {{}}
    return "";
  }}
  static time(iso) {{
    if (!iso) return "—";
    const d = new Date(iso);
    if (isNaN(d.getTime())) return String(iso).slice(0, 16);
    return d.toLocaleString([], {{month: "short", day: "numeric", hour: "numeric", minute: "2-digit"}});
  }}
  static age(hours) {{
    if (hours == null || isNaN(hours)) return "—";
    const mins = Math.max(0, Math.round(hours * 60));
    const h = Math.floor(mins / 60);
    const m = mins % 60;
    return h === 0 ? `${{m}}m ago` : `${{h}}h ${{m}}m ago`;
  }}
}}

class TableRenderer {{
  static render(tableEl, headers, rows, emptyMsg) {{
    if (!tableEl) return;
    if (!rows || !rows.length) {{
      tableEl.innerHTML = `<tbody><tr><td>${{Formatters.esc(emptyMsg || "No records yet.")}}</td></tr></tbody>`;
      return;
    }}
    const head = "<thead><tr>" + headers.map(h => `<th>${{Formatters.esc(h)}}</th>`).join("") + "</tr></thead>";
    const body = "<tbody>" + rows.map(r => "<tr>" + r.map(c => `<td>${{c}}</td>`).join("") + "</tr>").join("") + "</tbody>";
    tableEl.innerHTML = head + body;
  }}

  static renderSortable(tableEl, columns, rows, opts = {{}}) {{
    if (!tableEl) return;
    const {{sortKey = "", sortDir = "desc", onSort, emptyMsg = "No records yet."}} = opts;
    const head = "<thead><tr>" + columns.map(col => {{
      if (!col.sortable) return `<th>${{Formatters.esc(col.label)}}</th>`;
      const isAct = col.key === sortKey;
      const arrow = isAct ? (sortDir === "asc" ? " &#9652;" : " &#9662;") : "";
      return `<th class="th-sort ${{isAct ? "active" : ""}}" data-sort-key="${{Formatters.esc(col.key)}}">${{Formatters.esc(col.label)}}${{arrow}}</th>`;
    }}).join("") + "</tr></thead>";
    const body = (!rows || !rows.length)
      ? `<tbody><tr><td colspan="${{columns.length}}">${{Formatters.esc(emptyMsg)}}</td></tr></tbody>`
      : "<tbody>" + rows.map(r => {{
          const rowCls = !Array.isArray(r) && r.rowClass ? ` class="${{Formatters.esc(r.rowClass)}}"` : "";
          const cells = Array.isArray(r) ? r : (r.cells || []);
          return `<tr${{rowCls}}>` + cells.map(c => `<td>${{c}}</td>`).join("") + "</tr>";
        }}).join("") + "</tbody>";
    tableEl.innerHTML = head + body;
    if (onSort && !tableEl._sortBound) {{
      tableEl._sortBound = true;
      tableEl.addEventListener("click", e => {{
        const th = e.target.closest("th[data-sort-key]");
        if (th && tableEl._onSortCb) tableEl._onSortCb(th.dataset.sortKey);
      }});
    }}
    tableEl._onSortCb = onSort || null;
  }}
}}

class FitFormat {{
  static deltaInfo(delta, current, target) {{
    if (delta == null || isNaN(delta)) return {{text: "—", cls: ""}};
    const txt = (delta > 0 ? "+" : "") + Number(delta).toFixed(1) + " lb";
    let cls = "warn";
    if (Math.abs(delta) >= 0.05 && target != null && current != null) {{
      const toward = (target < current && delta < 0) || (target > current && delta > 0);
      cls = toward ? "up" : "dn";
    }} else if (Math.abs(delta) < 0.05) {{
      cls = "";
    }}
    return {{text: txt, cls}};
  }}

  static entryDetails(entry) {{
    const parts = [];
    if (entry.sets != null || entry.reps != null) {{
      let lift = `${{entry.sets ?? 0}}x${{entry.reps ?? 0}}`;
      if (entry.load_lbs != null) lift += ` @ ${{entry.load_lbs}}lb`;
      parts.push(lift);
    }} else if (entry.load_lbs != null) {{
      parts.push(`${{entry.load_lbs}}lb`);
    }}
    if (entry.distance_mi != null) parts.push(`${{entry.distance_mi}} mi`);
    if (entry.strain != null && entry.entry_kind !== "metric") parts.push(`Str ${{entry.strain}}`);
    if (entry.avg_hr != null && entry.entry_kind !== "metric") parts.push(`${{entry.avg_hr}}bpm`);
    return parts.length ? parts.join(" · ") : "—";
  }}

  static bodyMetrics(entry) {{
    const parts = [];
    if (entry.recovery_pct != null) parts.push(`${{entry.recovery_pct}}% rec`);
    if (entry.hrv_ms != null) parts.push(`${{entry.hrv_ms}}ms`);
    if (entry.rhr_bpm != null) parts.push(`${{entry.rhr_bpm}}bpm`);
    if (entry.strain != null && entry.entry_kind === "metric") parts.push(`Str ${{entry.strain}}`);
    if (entry.weight_lbs != null) parts.push(`${{entry.weight_lbs}} lb`);
    if (entry.body_fat_pct != null) parts.push(`${{entry.body_fat_pct}}%`);
    if (entry.sleep_hours != null) parts.push(`${{entry.sleep_hours}}h`);
    if (entry.steps != null) parts.push(`${{Number(entry.steps).toLocaleString()}} st`);
    return parts.length ? parts.join(" · ") : "—";
  }}

  static recoveryClass(pct) {{
    if (pct == null || isNaN(pct)) return "";
    if (pct >= 67) return "up";
    if (pct >= 34) return "warn";
    return "dn";
  }}

  static progressBar(pct, met) {{
    const clamped = Math.max(0, Math.min(100, Number(pct) || 0));
    return `<div class="fit-prog-track"><div class="fit-prog-fill ${{met ? "up" : ""}}" style="width:${{clamped.toFixed(1)}}%"></div></div>`;
  }}

  static hm(minutes) {{
    const m = Math.max(0, Math.round(Number(minutes) || 0));
    const h = Math.floor(m / 60);
    const rem = m % 60;
    return h === 0 ? `${{rem}}m` : `${{h}}h ${{rem}}m`;
  }}
}}

class SvgChartRenderer {{
  static _syncBox(svg, fallbackW, h) {{
    const rect = svg.getBoundingClientRect ? svg.getBoundingClientRect() : null;
    const w = Math.max(360, Math.round((rect && rect.width) ? rect.width : fallbackW));
    svg.setAttribute("viewBox", `0 0 ${{w}} ${{h}}`);
    return w;
  }}
  static renderEquity(svg, series, w, h, readoutEl = null) {{
    if (!svg) return;
    if (!series || !series.length) {{
      svg.innerHTML = `<text x="16" y="${{Math.round(h / 2)}}" fill="#7e8796" font-size="11" font-family="monospace">No sessions recorded yet</text>`;
      svg._fitHit = null;
      return;
    }}
    const vals = series.flatMap(p => [p.strategy, p.cash, p.buy_hold]).filter(v => typeof v === "number");
    const min = Math.min(...vals) - 200, max = Math.max(...vals) + 200;
    const span = Math.max(1, max - min);
    const padX = 14, padY = 12;
    const xAt = i => series.length === 1 ? w / 2 : padX + ((w - padX * 2) * i) / (series.length - 1);
    const yAt = v => (h - padY) - ((v - min) * (h - padY * 2)) / span;
    const pts = key => series.map((p, i) => `${{xAt(i).toFixed(1)}},${{yAt(p[key]).toFixed(1)}}`).join(" ");
    const last = series[series.length - 1];
    const color = last.strategy >= last.cash ? "#2bc47d" : "#eb5757";
    svg.innerHTML =
      `<polyline fill="none" stroke="#3c4252" stroke-width="1.2" stroke-dasharray="3 3" points="${{pts("cash")}}"/>` +
      `<polyline fill="none" stroke="#7e8796" stroke-width="1.5" points="${{pts("buy_hold")}}"/>` +
      `<polyline fill="none" stroke="${{color}}" stroke-width="2.4" points="${{pts("strategy")}}"/>` +
      `<circle cx="${{xAt(series.length - 1).toFixed(1)}}" cy="${{yAt(last.strategy).toFixed(1)}}" r="3.4" fill="${{color}}"/>` +
      `<g class="fit-svg-hover"></g>`;
    if (readoutEl) {{
      const items = series.map((p, i) => ({{
        cx: xAt(i),
        cy: yAt(p.strategy),
        data: p,
      }}));
      svg._fitHit = {{mode: "x", w, h, padT: padY, padB: padY, items}};
      const show = (item, pinned) => {{
        if (!item) {{
          readoutEl.textContent = "Hover or tap chart to inspect daily account values";
          readoutEl.classList.remove("pinned");
          return;
        }}
        const d = item.data;
        readoutEl.innerHTML = `${{pinned ? "<b>PINNED</b> · " : ""}}${{Formatters.esc(d.session || "Day")}} · Bot <b>${{Formatters.usd(d.strategy)}}</b> · Cash ${{Formatters.usd(d.cash)}} · SPY ${{Formatters.usd(d.buy_hold)}}`;
        readoutEl.classList.toggle("pinned", !!pinned);
      }};
      this.bindInteractive(svg, {{onHover: it => show(it, false), onPin: it => show(it, true)}});
    }}
  }}

  static renderLabBars(svg, trials, w, h, limit, readoutEl = null) {{
    if (!svg) return;
    if (!trials || !trials.length) {{
      svg.innerHTML = `<text x="16" y="${{Math.round(h / 2)}}" fill="#7e8796" font-size="11" font-family="monospace">No tests run yet</text>`;
      svg._fitHit = null;
      return;
    }}
    const list = trials.slice(0, limit);
    const maxAbs = Math.max(100, ...list.map(t => Math.abs(t.excess_vs_bh_cents || 0)));
    const zeroX = Math.round(w * 0.52), barW = Math.round(w * 0.30);
    const stepY = Math.max(15, Math.floor((h - 14) / Math.max(1, list.length)));
    let out = `<line x1="${{zeroX}}" y1="6" x2="${{zeroX}}" y2="${{h - 6}}" stroke="#2e3442" stroke-width="1"/>`;
    const items = [];
    list.forEach((t, idx) => {{
      const y = 8 + idx * stepY;
      const ex = t.excess_vs_bh_cents || 0;
      const bw = Math.max(2, (Math.abs(ex) / maxAbs) * barW);
      const x = ex >= 0 ? zeroX : zeroX - bw;
      const fill = ex >= 0 ? "#2bc47d" : "#eb5757";
      out += `<text x="8" y="${{y + 9}}" fill="#7e8796" font-size="9.5" font-family="monospace">${{Formatters.esc(t.trial.slice(0, 14))}}</text>`;
      out += `<rect x="${{x.toFixed(1)}}" y="${{y}}" width="${{bw.toFixed(1)}}" height="10" fill="${{fill}}"/>`;
      out += `<text x="${{w - 64}}" y="${{y + 9}}" fill="${{fill}}" font-size="9.5" font-family="monospace">${{Formatters.esc(Formatters.usd(ex))}}</text>`;
      items.push({{cx: x + bw / 2, cy: y + 5, bar: {{x, y, w: bw, h: 10}}, data: t}});
    }});
    svg.innerHTML = out + `<g class="fit-svg-hover"></g>`;
    if (readoutEl) {{
      svg._fitHit = {{mode: "xy", w, h, padT: 6, padB: 6, items}};
      const show = (item, pinned) => {{
        if (!item) {{
          readoutEl.textContent = "Hover or tap any bar to inspect test profit, dip, and pass status";
          readoutEl.classList.remove("pinned");
          return;
        }}
        const t = item.data;
        readoutEl.innerHTML = `${{pinned ? "<b>PINNED</b> · " : ""}}<b>${{Formatters.esc(t.trial)}}</b> · Vs Hold <b>${{Formatters.usd(t.excess_vs_bh_cents || 0)}}</b> · Dip ${{(t.max_drawdown_bps / 100).toFixed(2)}}% · Passed: ${{t.passed_gate ? "YES" : "NO"}}`;
        readoutEl.classList.toggle("pinned", !!pinned);
      }};
      this.bindInteractive(svg, {{onHover: it => show(it, false), onPin: it => show(it, true)}});
    }}
  }}

  static _drawCrosshair(svg, item) {{
    const g = svg?.querySelector(".fit-svg-hover");
    const meta = svg?._fitHit;
    if (!g || !meta) return;
    if (!item) {{
      g.innerHTML = "";
      return;
    }}
    let h = `<line x1="${{item.cx.toFixed(1)}}" y1="${{meta.padT}}" x2="${{item.cx.toFixed(1)}}" y2="${{meta.h - meta.padB}}" stroke="#eba12a" stroke-width="1" stroke-dasharray="2 2"/>`;
    if (item.bar) {{
      const b = item.bar;
      h += `<rect x="${{b.x.toFixed(1)}}" y="${{b.y.toFixed(1)}}" width="${{b.w.toFixed(1)}}" height="${{b.h.toFixed(1)}}" fill="none" stroke="#f4f5f7" stroke-width="1.5"/>`;
    }} else if (item.cy != null) {{
      h += `<circle cx="${{item.cx.toFixed(1)}}" cy="${{item.cy.toFixed(1)}}" r="5.2" fill="none" stroke="#f4f5f7" stroke-width="1.6"/>`;
    }}
    g.innerHTML = h;
  }}

  static bindInteractive(svg, callbacks) {{
    if (!svg) return;
    svg._fitCb = callbacks;
    if (svg._fitBound) return;
    svg._fitBound = true;
    const hitFromEvent = e => {{
      const meta = svg._fitHit;
      if (!meta || !meta.items || !meta.items.length) return null;
      const rect = svg.getBoundingClientRect();
      if (!rect.width) return null;
      const svgX = ((e.clientX - rect.left) / rect.width) * meta.w;
      const svgY = rect.height ? ((e.clientY - rect.top) / rect.height) * meta.h : 0;
      const isXY = meta.mode === "xy" && rect.height > 0;
      let best = meta.items[0];
      let bestDist = Infinity;
      for (const it of meta.items) {{
        const d = isXY && it.cy != null ? Math.hypot(svgX - it.cx, svgY - it.cy) : Math.abs(svgX - it.cx);
        if (d < bestDist) {{ bestDist = d; best = it; }}
      }}
      return best;
    }};
    svg.addEventListener("pointermove", e => {{
      const item = hitFromEvent(e);
      if (!item) return;
      SvgChartRenderer._drawCrosshair(svg, item);
      svg._fitCb?.onInspect?.(item.data, false);
    }});
    svg.addEventListener("pointerleave", () => {{
      const pin = svg._fitHit?.pinnedItem || null;
      SvgChartRenderer._drawCrosshair(svg, pin);
      svg._fitCb?.onLeave?.();
    }});
    svg.addEventListener("click", e => {{
      const item = hitFromEvent(e);
      if (item) svg._fitCb?.onSelect?.(item.data);
    }});
  }}

  static renderWeightTrend(svg, series, targetWeight, fallbackW, h, opts = {{}}) {{
    if (!svg) return;
    const w = SvgChartRenderer._syncBox(svg, fallbackW, h);
    const {{showRolling = true, pinnedDate = ""}} = opts;
    if (!series || !series.length) {{
      svg._fitHit = null;
      svg.innerHTML = `<text x="16" y="${{Math.round(h / 2)}}" fill="#7e8796" font-size="11" font-family="monospace">No weigh-ins in selected window</text>`;
      return;
    }}
    const parsed = series.map((p, idx) => {{
      const ms = Date.parse((p.date || "") + "T00:00:00Z");
      const day = isNaN(ms) ? idx : Math.floor(ms / 86400000);
      return {{...p, day}};
    }});
    const vals = parsed.flatMap(p => showRolling ? [p.weight_lbs, p.rolling_lbs] : [p.weight_lbs]).filter(v => typeof v === "number");
    if (targetWeight != null && !isNaN(targetWeight)) vals.push(Number(targetWeight));
    const min = Math.min(...vals) - 1.5;
    const max = Math.max(...vals) + 1.5;
    const span = Math.max(1, max - min);
    const padL = 44, padR = 18, padT = 16, padB = 22;
    const plotW = w - padL - padR;
    const plotH = h - padT - padB;
    const minDay = parsed[0].day;
    const maxDay = parsed[parsed.length - 1].day;
    const totalDays = Math.max(1, maxDay - minDay);
    const xAtDay = day => (parsed.length === 1 || totalDays === 0) ? padL + plotW / 2 : padL + (plotW * (day - minDay)) / totalDays;
    const yAt = v => padT + plotH - ((v - min) * plotH) / span;

    let out = "";
    [min + span * 0.15, min + span * 0.5, min + span * 0.85].forEach(tick => {{
      const y = yAt(tick);
      out += `<line x1="${{padL}}" y1="${{y.toFixed(1)}}" x2="${{w - padR}}" y2="${{y.toFixed(1)}}" stroke="#1c2029" stroke-width="1"/>`;
      out += `<text x="6" y="${{(y + 3).toFixed(1)}}" fill="#7e8796" font-size="9" font-family="monospace">${{tick.toFixed(1)}}</text>`;
    }});

    if (totalDays >= 20) {{
      const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
      const startDt = new Date(minDay * 86400000);
      let cursor = new Date(Date.UTC(startDt.getUTCFullYear(), startDt.getUTCMonth(), 1));
      if (cursor.getTime() < minDay * 86400000) cursor.setUTCMonth(cursor.getUTCMonth() + 1);
      let lastLblX = -999;
      while (cursor.getTime() <= maxDay * 86400000) {{
        const cDay = Math.floor(cursor.getTime() / 86400000);
        const mx = xAtDay(cDay);
        out += `<line x1="${{mx.toFixed(1)}}" y1="${{padT}}" x2="${{mx.toFixed(1)}}" y2="${{h - padB}}" stroke="#11151d" stroke-width="1"/>`;
        if (mx - lastLblX >= 44 && mx >= padL && mx <= w - padR - 14) {{
          out += `<text x="${{mx.toFixed(1)}}" y="${{h - 5}}" text-anchor="middle" fill="#7e8796" font-size="9" font-family="monospace">${{months[cursor.getUTCMonth()]}}</text>`;
          lastLblX = mx;
        }}
        cursor.setUTCMonth(cursor.getUTCMonth() + 1);
      }}
    }} else {{
      out += `<text x="${{padL}}" y="${{h - 5}}" fill="#7e8796" font-size="9" font-family="monospace">${{Formatters.esc(parsed[0].date)}}</text>`;
      if (parsed.length > 1) {{
        out += `<text x="${{w - padR - 62}}" y="${{h - 5}}" fill="#7e8796" font-size="9" font-family="monospace">${{Formatters.esc(parsed[parsed.length - 1].date)}}</text>`;
      }}
    }}

    if (targetWeight != null && !isNaN(targetWeight)) {{
      const ty = yAt(Number(targetWeight));
      out += `<line x1="${{padL}}" y1="${{ty.toFixed(1)}}" x2="${{w - padR}}" y2="${{ty.toFixed(1)}}" stroke="#eba12a" stroke-width="1.2" stroke-dasharray="4 3"/>`;
      out += `<text x="${{w - padR - 68}}" y="${{Math.max(12, ty - 4).toFixed(1)}}" fill="#eba12a" font-size="9" font-family="monospace">GOAL ${{Number(targetWeight).toFixed(1)}}</text>`;
    }}

    const first = parsed[0], last = parsed[parsed.length - 1];
    const trendColor = (targetWeight != null)
      ? (Math.abs(last.rolling_lbs - targetWeight) <= Math.abs(first.rolling_lbs - targetWeight) ? "#2bc47d" : "#eb5757")
      : "#eba12a";

    const segments = [];
    let curSeg = [parsed[0]];
    for (let i = 1; i < parsed.length; i++) {{
      const prev = parsed[i - 1], pt = parsed[i];
      const gap = pt.gap_days != null ? pt.gap_days : (pt.day - prev.day);
      if (gap >= 14) {{
        segments.push(curSeg);
        curSeg = [pt];
        const x1 = xAtDay(prev.day), y1 = yAt(prev.rolling_lbs);
        const x2 = xAtDay(pt.day), y2 = yAt(pt.rolling_lbs);
        out += `<line x1="${{x1.toFixed(1)}}" y1="${{y1.toFixed(1)}}" x2="${{x2.toFixed(1)}}" y2="${{y2.toFixed(1)}}" stroke="#2e3442" stroke-width="1.2" stroke-dasharray="4 4"/>`;
        if (x2 - x1 >= 34) {{
          const midX = (x1 + x2) / 2;
          const midY = Math.max(padT + 10, Math.min(h - padB - 6, (y1 + y2) / 2 - 6));
          out += `<text x="${{midX.toFixed(1)}}" y="${{midY.toFixed(1)}}" text-anchor="middle" fill="#7e8796" font-size="8.5" font-family="monospace">${{gap}}d gap</text>`;
        }}
      }} else {{
        curSeg.push(pt);
      }}
    }}
    segments.push(curSeg);

    segments.forEach(seg => {{
      if (seg.length > 1) {{
        const rawPts = seg.map(p => `${{xAtDay(p.day).toFixed(1)}},${{yAt(p.weight_lbs).toFixed(1)}}`).join(" ");
        out += `<polyline fill="none" stroke="#7e8796" stroke-width="1.3" points="${{rawPts}}"/>`;
        if (showRolling) {{
          const rollPts = seg.map(p => `${{xAtDay(p.day).toFixed(1)}},${{yAt(p.rolling_lbs).toFixed(1)}}`).join(" ");
          out += `<polyline fill="none" stroke="${{trendColor}}" stroke-width="2.4" points="${{rollPts}}"/>`;
        }}
      }} else if (showRolling) {{
        const p = seg[0];
        out += `<circle cx="${{xAtDay(p.day).toFixed(1)}}" cy="${{yAt(p.rolling_lbs).toFixed(1)}}" r="3.4" fill="none" stroke="${{trendColor}}" stroke-width="1.6"/>`;
      }}
    }});

    const items = [];
    let pinnedItem = null;
    parsed.forEach(p => {{
      const cx = xAtDay(p.day), cy = yAt(p.weight_lbs);
      const isPin = pinnedDate && p.date === pinnedDate;
      const item = {{cx, cy, data: p}};
      items.push(item);
      if (isPin) pinnedItem = item;
      out += `<circle cx="${{cx.toFixed(1)}}" cy="${{cy.toFixed(1)}}" r="2.7" fill="${{isPin ? "#eba12a" : "#7e8796"}}"><title>${{Formatters.esc(p.date)}}: ${{p.weight_lbs}} lb</title></circle>`;
    }});
    out += `<circle cx="${{xAtDay(last.day).toFixed(1)}}" cy="${{yAt(showRolling ? last.rolling_lbs : last.weight_lbs).toFixed(1)}}" r="3.6" fill="${{trendColor}}"/>`;
    out += `<g class="fit-svg-hover"></g>`;
    svg.innerHTML = out;
    svg._fitHit = {{w, h, padT, padB, items, pinnedItem}};
    if (pinnedItem) SvgChartRenderer._drawCrosshair(svg, pinnedItem);
  }}

  static renderWeeklyMinutesBars(svg, weeks, goalVal, fallbackW, h, opts = {{}}) {{
    if (!svg) return;
    const w = SvgChartRenderer._syncBox(svg, fallbackW, h);
    const {{metric = "minutes", pinnedWeek = ""}} = opts;
    if (!weeks || !weeks.length) {{
      svg._fitHit = null;
      svg.innerHTML = `<text x="16" y="${{Math.round(h / 2)}}" fill="#7e8796" font-size="11" font-family="monospace">No weekly data yet</text>`;
      return;
    }}
    const unit = metric === "workouts" ? "x" : "m";
    const goal = Math.max(1, Number(goalVal) || (metric === "workouts" ? 5 : 150));
    const maxVal = Math.max(goal * 1.15, ...weeks.map(x => Number(x[metric] || 0)), metric === "workouts" ? 5 : 30);
    const padL = 34, padR = 12, padT = 18, padB = 22;
    const plotW = w - padL - padR;
    const plotH = h - padT - padB;
    const baseY = padT + plotH;
    const yAt = v => baseY - (v / maxVal) * plotH;
    const goalY = yAt(goal);

    let out = `<line x1="${{padL}}" y1="${{baseY}}" x2="${{w - padR}}" y2="${{baseY}}" stroke="#2e3442" stroke-width="1"/>`;
    out += `<line x1="${{padL}}" y1="${{goalY.toFixed(1)}}" x2="${{w - padR}}" y2="${{goalY.toFixed(1)}}" stroke="#eba12a" stroke-width="1.2" stroke-dasharray="4 3"/>`;
    out += `<text x="4" y="${{(goalY + 3).toFixed(1)}}" fill="#eba12a" font-size="9" font-family="monospace">${{goal}}${{unit}}</text>`;

    const slotW = plotW / weeks.length;
    const barW = Math.min(44, Math.max(8, slotW * 0.58));
    const items = [];
    let pinnedItem = null;
    const lblStep = Math.max(1, Math.ceil(weeks.length / 10));
    weeks.forEach((wk, i) => {{
      const v = Number(wk[metric] || 0);
      const bh = v > 0 ? Math.max(3, (v / maxVal) * plotH) : 2;
      const bx = padL + i * slotW + (slotW - barW) / 2;
      const by = baseY - bh;
      const isPin = pinnedWeek && wk.week_start === pinnedWeek;
      const fill = v >= goal ? "#2bc47d" : (v > 0 ? "#eba12a" : "#1c2029");
      const item = {{cx: bx + barW / 2, bar: {{x: bx, y: by, w: barW, h: bh}}, data: wk}};
      items.push(item);
      if (isPin) pinnedItem = item;
      out += `<rect x="${{bx.toFixed(1)}}" y="${{by.toFixed(1)}}" width="${{barW.toFixed(1)}}" height="${{bh.toFixed(1)}}" fill="${{fill}}"><title>Week ${{Formatters.esc(wk.week_start)}}: ${{wk.minutes || 0}}m · ${{wk.workouts || 0}}x</title></rect>`;
      if (v > 0 && weeks.length <= 16) {{
        out += `<text x="${{(bx + barW / 2).toFixed(1)}}" y="${{Math.max(11, by - 4).toFixed(1)}}" text-anchor="middle" fill="${{fill}}" font-size="8.5" font-family="monospace">${{v}}${{unit}}</text>`;
      }}
      if (i % lblStep === 0 || i === weeks.length - 1) {{
        out += `<text x="${{(bx + barW / 2).toFixed(1)}}" y="${{h - 6}}" text-anchor="middle" fill="${{isPin ? "#eba12a" : "#7e8796"}}" font-size="8.5" font-family="monospace">${{Formatters.esc(wk.label)}}</text>`;
      }}
    }});
    out += `<g class="fit-svg-hover"></g>`;
    svg.innerHTML = out;
    svg._fitHit = {{w, h, padT, padB, items, pinnedItem}};
    if (pinnedItem) SvgChartRenderer._drawCrosshair(svg, pinnedItem);
  }}

  static renderRecoveryTrend(svg, series, fallbackW, h, opts = {{}}) {{
    if (!svg) return;
    const w = SvgChartRenderer._syncBox(svg, fallbackW, h);
    const {{metric = "recovery", showStrain = true, pinnedDate = ""}} = opts;
    if (!series || !series.length) {{
      svg._fitHit = null;
      svg.innerHTML = `<text x="16" y="${{Math.round(h / 2)}}" fill="#7e8796" font-size="11" font-family="monospace">No biometric cycles in selected window</text>`;
      return;
    }}
    const fieldMap = {{
      recovery: {{key: "recovery_pct", min: 0, max: 100, ticks: [33, 67], suffix: "%"}},
      hrv: {{key: "hrv_ms", min: 0, max: Math.max(100, ...series.map(x => Number(x.hrv_ms || 0)) ) * 1.1, ticks: [50, 100], suffix: "ms"}},
      rhr: {{key: "rhr_bpm", min: 35, max: Math.max(85, ...series.map(x => Number(x.rhr_bpm || 0)) ) + 5, ticks: [50, 70], suffix: ""}},
      sleep: {{key: "sleep_hours", min: 0, max: 12, ticks: [6, 8], suffix: "h"}},
    }};
    const cfg = fieldMap[metric] || fieldMap.recovery;
    const span = Math.max(1, cfg.max - cfg.min);
    const padL = 36, padR = 30, padT = 16, padB = 22;
    const plotW = w - padL - padR;
    const plotH = h - padT - padB;
    const baseY = padT + plotH;
    const yMetric = v => baseY - (Math.max(0, Math.min(span, v - cfg.min)) / span) * plotH;
    const yStr = v => baseY - (Math.max(0, Math.min(21, v)) / 21) * plotH;

    let out = `<line x1="${{padL}}" y1="${{baseY}}" x2="${{w - padR}}" y2="${{baseY}}" stroke="#2e3442" stroke-width="1"/>`;
    cfg.ticks.forEach(tk => {{
      if (tk < cfg.min || tk > cfg.max) return;
      const y = yMetric(tk);
      out += `<line x1="${{padL}}" y1="${{y.toFixed(1)}}" x2="${{w - padR}}" y2="${{y.toFixed(1)}}" stroke="#1c2029" stroke-width="1" stroke-dasharray="3 3"/>`;
      out += `<text x="4" y="${{(y + 3).toFixed(1)}}" fill="#7e8796" font-size="9" font-family="monospace">${{tk}}${{cfg.suffix}}</text>`;
    }});

    const slotW = plotW / series.length;
    const barW = Math.min(18, Math.max(2.5, slotW * 0.65));
    const strainPts = [];
    const items = [];
    let pinnedItem = null;
    series.forEach((pt, i) => {{
      const cx = padL + i * slotW + slotW / 2;
      const val = pt[cfg.key];
      let barObj = null;
      if (val != null) {{
        const topY = yMetric(Number(val));
        const bh = Math.max(2, baseY - topY);
        const by = baseY - bh;
        let fill = "#eba12a";
        if (metric === "recovery") fill = val >= 67 ? "#2bc47d" : (val >= 34 ? "#eba12a" : "#eb5757");
        else if (metric === "sleep") fill = val >= 7.5 ? "#2bc47d" : (val >= 6.5 ? "#eba12a" : "#eb5757");
        else if (metric === "hrv") fill = val >= 70 ? "#2bc47d" : (val >= 45 ? "#eba12a" : "#eb5757");
        else if (metric === "rhr") fill = val <= 58 ? "#2bc47d" : (val <= 68 ? "#eba12a" : "#eb5757");
        barObj = {{x: cx - barW / 2, y: by, w: barW, h: bh}};
        out += `<rect x="${{barObj.x.toFixed(1)}}" y="${{by.toFixed(1)}}" width="${{barW.toFixed(1)}}" height="${{bh.toFixed(1)}}" fill="${{fill}}" fill-opacity="0.82"><title>${{Formatters.esc(pt.date)}} · Rec ${{pt.recovery_pct ?? "—"}}% · HRV ${{pt.hrv_ms ?? "—"}}ms · Strain ${{pt.strain ?? "—"}}</title></rect>`;
      }}
      if (showStrain && pt.strain != null) {{
        strainPts.push(`${{cx.toFixed(1)}},${{yStr(pt.strain).toFixed(1)}}`);
      }}
      const item = {{cx, cy: val != null ? yMetric(Number(val)) : baseY - 4, bar: barObj, data: pt}};
      items.push(item);
      if (pinnedDate && pt.date === pinnedDate) pinnedItem = item;
    }});
    if (showStrain && strainPts.length > 1) {{
      out += `<polyline fill="none" stroke="#f4f5f7" stroke-width="1.5" points="${{strainPts.join(" ")}}"/>`;
    }}
    out += `<text x="${{padL}}" y="${{h - 6}}" fill="#7e8796" font-size="9" font-family="monospace">${{Formatters.esc(series[0].date)}}</text>`;
    if (series.length > 1) {{
      out += `<text x="${{w - padR - 62}}" y="${{h - 6}}" fill="#7e8796" font-size="9" font-family="monospace">${{Formatters.esc(series[series.length - 1].date)}}</text>`;
    }}
    out += `<g class="fit-svg-hover"></g>`;
    svg.innerHTML = out;
    svg._fitHit = {{w, h, padT, padB, items, pinnedItem}};
    if (pinnedItem) SvgChartRenderer._drawCrosshair(svg, pinnedItem);
  }}
}}

class PageRouter {{
  constructor(pages) {{
    this.pages = pages.map(p => p.page_id);
    this.current = "home";
    this.indicator = document.getElementById("page-indicator");
    this._bindEvents();
    const initialHash = location.hash ? location.hash.slice(1) : (typeof DEFAULT_PAGE === "string" && DEFAULT_PAGE ? DEFAULT_PAGE : "home");
    this.go(initialHash, false);
  }}

  _bindEvents() {{
    const drop = document.getElementById("trading-drop");
    const dropBtn = document.getElementById("trading-drop-btn");
    document.getElementById("os-tabs").addEventListener("click", e => {{
      const item = e.target.closest("[data-tab]");
      if (item && item.dataset.tab) {{
        this.go(item.dataset.tab);
        return;
      }}
      if (e.target.closest("#trading-drop-btn")) {{
        const open = drop.classList.toggle("open");
        dropBtn.setAttribute("aria-expanded", String(open));
      }}
    }});
    document.getElementById("os-brand").addEventListener("click", () => this.go("home"));
    document.getElementById("prev-page-btn").addEventListener("click", () => this.prev());
    document.getElementById("next-page-btn").addEventListener("click", () => this.next());
    document.getElementById("fs-btn").addEventListener("click", () => {{
      if (window.pywebview && window.pywebview.api && window.pywebview.api.toggle_fullscreen) {{
        window.pywebview.api.toggle_fullscreen();
      }} else if (!document.fullscreenElement) {{
        document.documentElement.requestFullscreen?.();
      }} else {{
        document.exitFullscreen?.();
      }}
    }});
    document.addEventListener("keydown", e => {{
      if (["INPUT", "TEXTAREA", "SELECT"].includes(e.target.tagName)) return;
      if (e.key === "ArrowRight" || e.key === "]") this.next();
      else if (e.key === "ArrowLeft" || e.key === "[") this.prev();
      else if (e.key.toLowerCase() === "h") this.go("home");
      else if (e.key.toLowerCase() === "f") document.getElementById("fs-btn").click();
      else if (e.key >= "1" && e.key <= "9") {{
        const idx = Number(e.key) - 1;
        if (this.pages[idx]) this.go(this.pages[idx]);
      }}
    }});
  }}

  go(pageId, pushHash = true) {{
    const target = this.pages.includes(pageId) ? pageId : "home";
    const tradingPages = new Set(["trading", "lab", "research", "ops"]);
    const isTrading = tradingPages.has(target);
    this.current = target;
    document.querySelectorAll(".tab-btn[data-tab]").forEach(b => b.classList.toggle("active", b.dataset.tab === target));
    document.getElementById("trading-drop-btn")?.classList.toggle("active", isTrading);
    if (isTrading) {{
      document.getElementById("trading-drop")?.classList.add("open");
      document.getElementById("trading-drop-btn")?.setAttribute("aria-expanded", "true");
    }}
    document.querySelectorAll(".nav-item[data-tab]").forEach(b => b.classList.toggle("active", b.dataset.tab === target));
    document.querySelectorAll(".view").forEach(v => v.classList.toggle("active", v.id === "view-" + target));
    const idx = this.pages.indexOf(target) + 1;
    if (this.indicator) this.indicator.textContent = `PAGE ${{idx}} / ${{this.pages.length}}`;
    if (pushHash && location.hash !== "#" + target) history.replaceState(null, "", "#" + target);
    const activeView = document.getElementById("view-" + target);
    if (activeView) activeView.scrollTop = 0;
    if (this.onTabChange) this.onTabChange(target);
  }}

  next() {{
    const idx = this.pages.indexOf(this.current);
    this.go(this.pages[(idx + 1) % this.pages.length]);
  }}

  prev() {{
    const idx = this.pages.indexOf(this.current);
    this.go(this.pages[(idx - 1 + this.pages.length) % this.pages.length]);
  }}
}}

class TileModalController {{
  constructor(onSaved) {{
    this.onSaved = onSaved;
    this.backdrop = document.getElementById("tile-modal-backdrop");
    this.form = document.getElementById("tile-form");
    this.errEl = document.getElementById("modal-err");
    this.delBtn = document.getElementById("modal-delete-btn");
    this.editingConfig = {{}};
    this._bindEvents();
  }}

  _bindEvents() {{
    document.getElementById("add-tile-btn").addEventListener("click", () => this.open(null));
    document.getElementById("modal-cancel-btn").addEventListener("click", () => this.close());
    this.backdrop.addEventListener("click", e => {{ if (e.target === this.backdrop) this.close(); }});
    this.form.addEventListener("submit", e => this._save(e));
    this.delBtn.addEventListener("click", () => this._delete());
  }}

  open(tile) {{
    this.errEl.textContent = "";
    this.editingConfig = (tile && tile.config) ? {{...tile.config}} : {{}};
    const span = (tile && tile.config && tile.config.span) || (tile && DEFAULT_SPANS[tile.tile_id]) || "1x1";
    document.getElementById("modal-heading").textContent = tile ? `Edit Tile · ${{tile.title}}` : "Add OS Tile";
    document.getElementById("f-tile-id").value = tile ? tile.tile_id : "";
    document.getElementById("f-title").value = tile ? tile.title : "";
    document.getElementById("f-subtitle").value = tile ? tile.subtitle : "";
    document.getElementById("f-category").value = tile ? tile.category : "app";
    document.getElementById("f-status").value = tile ? tile.status : "standby";
    document.getElementById("f-span").value = span;
    document.getElementById("f-storage").value = tile ? tile.storage_label : "Local";
    document.getElementById("f-schedule").value = tile ? tile.schedule_label : "On Demand";
    document.getElementById("f-metric-label").value = tile ? tile.metric_label : "";
    document.getElementById("f-metric-value").value = tile ? tile.metric_value : "";
    document.getElementById("f-target-page").value = tile ? tile.target_page : "";
    document.getElementById("f-sort-order").value = tile ? tile.sort_order : 150;
    document.getElementById("f-detail").value = tile ? tile.detail_text : "";
    document.getElementById("f-pinned").checked = tile ? Boolean(tile.pinned) : false;
    this.delBtn.style.display = tile ? "inline-flex" : "none";
    this.backdrop.classList.add("open");
  }}

  close() {{
    this.backdrop.classList.remove("open");
  }}

  async _save(e) {{
    e.preventDefault();
    this.errEl.textContent = "";
    const targetPage = document.getElementById("f-target-page").value.trim();
    const nextConfig = {{...this.editingConfig, span: document.getElementById("f-span").value}};
    const payload = {{
      tile_id: document.getElementById("f-tile-id").value.trim() || undefined,
      title: document.getElementById("f-title").value.trim(),
      subtitle: document.getElementById("f-subtitle").value.trim(),
      category: document.getElementById("f-category").value,
      kind: targetPage ? (targetPage.startsWith("/") ? "external_link" : "internal_page") : "metric",
      target_page: targetPage,
      storage_label: document.getElementById("f-storage").value.trim(),
      schedule_label: document.getElementById("f-schedule").value.trim(),
      status: document.getElementById("f-status").value,
      metric_label: document.getElementById("f-metric-label").value.trim(),
      metric_value: document.getElementById("f-metric-value").value.trim(),
      detail_text: document.getElementById("f-detail").value.trim(),
      pinned: document.getElementById("f-pinned").checked,
      sort_order: Number(document.getElementById("f-sort-order").value || 150),
      config: nextConfig,
    }};
    try {{
      const resp = await fetch("/console/tiles", {{
        method: "POST",
        headers: {{"Content-Type": "application/json"}},
        body: JSON.stringify(payload),
      }});
      const data = await resp.json();
      if (!resp.ok || !data.ok) throw new Error(data.error || "Save failed");
      this.close();
      this.onSaved(data.state);
    }} catch (err) {{
      this.errEl.textContent = err.message;
    }}
  }}

  async _delete() {{
    const tileId = document.getElementById("f-tile-id").value.trim();
    if (!tileId) return;
    try {{
      const resp = await fetch("/console/tiles/delete", {{
        method: "POST",
        headers: {{"Content-Type": "application/json"}},
        body: JSON.stringify({{tile_id: tileId}}),
      }});
      const data = await resp.json();
      if (!resp.ok || !data.ok) throw new Error(data.error || "Delete failed");
      this.close();
      this.onSaved(data.state);
    }} catch (err) {{
      this.errEl.textContent = err.message;
    }}
  }}
}}

class TileGridController {{
  constructor(router, modal, onStateUpdate) {{
    this.router = router;
    this.modal = modal;
    this.onStateUpdate = onStateUpdate;
    this.activeCat = "all";
    this.gridEl = document.getElementById("tile-grid");
    this.state = {{}};
    this.tiles = [];
    this.watchlist = [];
    this.external = {{}};
    this.devices = [];
    this.fitLogs = [];
    this.fitGoals = {{}};
    this.fitSummary = {{}};
    this.report = INITIAL_REPORT;
    this._bindEvents();
  }}

  _bindEvents() {{
    document.getElementById("cat-bar").addEventListener("click", e => {{
      const btn = e.target.closest(".cat-btn");
      if (!btn) return;
      this.activeCat = btn.dataset.cat;
      document.querySelectorAll(".cat-btn").forEach(b => b.classList.toggle("active", b === btn));
      this.router.go("home");
      this.render();
    }});

    this.gridEl.addEventListener("submit", async e => {{
      if (e.target.closest(".quick-inbox")) {{
        e.preventDefault();
        const body = e.target.querySelector("input").value.trim();
        if (body) this.writeInbox(e.target.querySelector("button"), {{body}});
        return;
      }}
      const ghForm = e.target.closest("#gh-sync-form");
      if (ghForm) {{
        e.preventDefault();
        e.stopPropagation();
        const input = ghForm.querySelector("#gh-user-input");
        const target = (input?.value || "octocat").trim();
        input.disabled = true;
        try {{
          const resp = await fetch("/console/external/refresh", {{
            method: "POST",
            headers: {{"Content-Type": "application/json"}},
            body: JSON.stringify({{source: "github", target}}),
          }});
          const data = await resp.json();
          if (resp.ok && data.ok) this.onStateUpdate(data.state);
        }} finally {{
          input.disabled = false;
        }}
        return;
      }}
      const form = e.target.closest("#wl-add-form");
      if (!form) return;
      e.preventDefault();
      e.stopPropagation();
      const input = form.querySelector("#wl-sym-input");
      const subBtn = form.querySelector("button[type='submit']");
      const errEl = form.parentElement?.querySelector("#wl-err");
      if (errEl) {{ errEl.textContent = ""; errEl.style.display = "none"; }}
      const sym = (input?.value || "").trim().toUpperCase();
      if (!sym) return;
      input.disabled = true;
      if (subBtn) subBtn.disabled = true;
      try {{
        const resp = await fetch("/console/watchlist", {{
          method: "POST",
          headers: {{"Content-Type": "application/json"}},
          body: JSON.stringify({{symbol: sym}}),
        }});
        const data = await resp.json().catch(() => ({{}}));
        if (resp.ok && data.ok) {{
          this.onStateUpdate(data.state);
        }} else if (errEl) {{
          errEl.textContent = data?.error || `Error ${{resp.status}}`;
          errEl.style.display = "block";
        }}
      }} catch (err) {{
        if (errEl) {{
          errEl.textContent = err?.message || "Network error";
          errEl.style.display = "block";
        }}
      }} finally {{
        input.disabled = false;
        if (subBtn) subBtn.disabled = false;
      }}
    }});

    this.gridEl.addEventListener("click", async e => {{
      if (e.target.closest(".quick-inbox")) {{
        const button = e.target.closest("[data-status]");
        if (button) this.writeInbox(button, {{status:button.dataset.status}}, button.dataset.id);
        return;
      }}
      if (e.target.closest("#wl-add-form") || e.target.closest("#gh-sync-form")) {{
        e.stopPropagation();
        return;
      }}
      const spBtn = e.target.closest("[data-sports-sync]");
      if (spBtn) {{
        e.stopPropagation();
        const resp = await fetch("/console/external/refresh", {{
          method: "POST",
          headers: {{"Content-Type": "application/json"}},
          body: JSON.stringify({{source: "sports", league: spBtn.dataset.sportsSync}}),
        }});
        const data = await resp.json();
        if (resp.ok && data.ok) this.onStateUpdate(data.state);
        return;
      }}
      const delSym = e.target.closest("[data-wl-del]");
      if (delSym) {{
        e.stopPropagation();
        if (delSym.disabled) return;
        delSym.disabled = true;
        try {{
          const resp = await fetch("/console/watchlist/delete", {{
            method: "POST",
            headers: {{"Content-Type": "application/json"}},
            body: JSON.stringify({{symbol: delSym.dataset.wlDel}}),
          }});
          const data = await resp.json().catch(() => ({{}}));
          if (resp.ok && data.ok) this.onStateUpdate(data.state);
        }} finally {{
          delSym.disabled = false;
        }}
        return;
      }}
      const editBtn = e.target.closest("[data-edit-tile]");
      if (editBtn) {{
        e.stopPropagation();
        const tile = this.tiles.find(t => t.tile_id === editBtn.dataset.editTile);
        if (tile) this.modal.open(tile);
        return;
      }}
      const card = e.target.closest(".tile");
      if (!card) return;
      const tile = this.tiles.find(t => t.tile_id === card.dataset.tileId);
      if (!tile) return;
      if (tile.kind === "internal_page" && tile.target_page) this.router.go(tile.target_page);
      else if (tile.kind === "external_link" && tile.target_page) window.open(tile.target_page, "_blank");
      else this.modal.open(tile);
    }});
  }}

  async loadInbox() {{
    const panel = this.gridEl.querySelector(".quick-inbox");
    if (!panel) return;
    const list = panel.querySelector('[role="status"]');
    const version = this.inboxVersion = (this.inboxVersion || 0) + 1;
    try {{
      const response = await fetch("/api/inbox", {{cache:"no-store"}});
      const data = await response.json();
      if (!response.ok || !data.ok) throw Error();
      if (version !== this.inboxVersion) return;
      const esc = Formatters.esc;
      list.innerHTML = data.items.map(row => {{
        const actions = [["read","Mark Read"],["done","Done"],["snoozed","Snooze 1h"],["archived","Archive"]];
        const controls = actions.filter(([status]) => status !== row.status || status === "snoozed")
          .map(([status,label]) => `<button type="button" class="tile-mini-btn" data-status="${{status}}" data-id="${{row.id}}">${{label}}</button>`).join("");
        return `<article>${{row.title ? "<strong>"+esc(row.title)+"</strong><br>" : ""}}${{esc(row.body)}}<small><b>${{esc(row.source)}}</b> &middot; ${{esc(row.status)}} &middot; ${{new Date(row.created_at).toLocaleString()}}</small>${{controls}}</article>`;
      }}).join("") || "Inbox clear";
    }} catch {{
      if (version === this.inboxVersion) list.textContent = "Inbox unavailable";
    }}
  }}

  async writeInbox(button, payload, id = null) {{
    button.disabled = true;
    try {{
      const response = await fetch("/api/inbox" + (id ? "/" + id : ""), {{
        method:id ? "PATCH" : "POST", headers:{{"Content-Type":"application/json"}},
        body:JSON.stringify(payload)
      }});
      if (!response.ok) throw Error();
      if (!id) button.form.reset();
      this.onInboxChange();
      await this.loadInbox();
    }} catch {{
      button.textContent = "Retry";
    }} finally {{
      button.disabled = false;
    }}
  }}

  _liveOverlay(tile) {{
    const r = this.report || {{}};
    const key = tile.config && tile.config.hydrate;
    if (key === "trading") {{
      const eq = ((r.paper || {{}}).forward_iex || {{}}).equity || [];
      const strat = eq.find(x => x.portfolio === "strategy");
      const cash = eq.find(x => x.portfolio === "cash");
      if (strat) {{
        const diff = strat.equity_cents - (cash ? cash.equity_cents : 100000);
        return {{
          metricValue: Formatters.usd(strat.equity_cents),
          metricClass: diff >= 0 ? "up" : "dn",
          status: r.status === "OK" ? "live" : "issue",
        }};
      }}
    }} else if (key === "watchlist") {{
      return {{metricValue: `${{this.watchlist.length}} TICKERS`, metricClass: "warn", status: "live"}};
    }} else if (key === "lab") {{
      const lab = r.lab || {{}};
      return {{metricValue: `${{lab.passed || 0}} / ${{lab.trials || 0}}`, metricClass: "warn", status: tile.status}};
    }} else if (key === "research") {{
      const counts = (r.research || {{}}).item_counts || {{}};
      const total = Object.values(counts).reduce((a, b) => a + b, 0);
      return {{metricValue: `${{total}} ITEMS`, metricClass: "up", status: tile.status}};
    }} else if (key === "ops") {{
      const alerts = (r.alerts || []).length;
      const ok = r.status === "OK";
      return {{metricValue: `${{r.status || "OK"}} · ${{alerts}}`, metricClass: ok ? "up" : "dn", status: ok ? "live" : "issue"}};
    }} else if (tile.tile_id === "droplet-server") {{
      const srv = this.external.server || {{}};
      const val = srv.mem_used_mb != null ? `${{srv.mem_used_mb}}/${{srv.mem_total_mb}} MB` : "LIVE";
      return {{metricValue: val, metricClass: "up", status: "live"}};
    }} else if (key === "macro") {{
      const mc = this.external.macro || {{}};
      return {{metricValue: mc.market_state || "—", metricClass: mc.market_state === "OPEN" ? "up" : "warn", status: "live"}};
    }} else if (key === "github") {{
      const gh = this.external.github || {{}};
      const evs = gh.events || [];
      return {{metricValue: gh.target ? `@${{gh.target}} · ${{evs.length}}` : "SET USER", metricClass: evs.length ? "up" : "warn", status: gh.error ? "issue" : "live"}};
    }} else if (key === "sports") {{
      const sp = this.external.sports || {{}};
      const games = sp.games || [];
      return {{metricValue: `${{sp.league || "NBA"}} · ${{games.length}}`, metricClass: games.length ? "up" : "warn", status: sp.error ? "issue" : "live"}};
    }} else if (key === "device") {{
      const devId = (tile.config && tile.config.device_id) || "";
      const dev = (this.devices || []).find(d => d.device_id === devId);
      if (!dev) return {{metricLabel: "Status", metricValue: "STANDBY", metricClass: "", status: "standby"}};
      return {{
        metricLabel: dev.online ? "CPU / RAM" : "Last Seen",
        metricValue: dev.online ? `${{dev.cpu_pct ?? 0}}% · ${{dev.ram_used_gb ?? 0}}G` : (dev.last_seen_label || "OFFLINE"),
        metricClass: dev.online ? "up" : "",
        status: dev.online ? "live" : "offline",
      }};
    }} else if (key === "fit") {{
      const fs = this.fitSummary || {{}};
      const fg = this.fitGoals || {{}};
      const wkMin = fs.week_minutes ?? 0;
      const wkGoal = fg.weekly_minutes_goal || 150;
      const pct = Math.round(fs.week_goal_pct ?? 0);
      const hasAny = (fs.total_entries || 0) > 0;
      return {{
        metricLabel: "Weekly Goal",
        metricValue: `${{wkMin}}/${{wkGoal}}m · ${{pct}}%`,
        metricClass: wkMin >= wkGoal ? "up" : (wkMin > 0 ? "warn" : ""),
        status: hasAny ? "live" : "standby",
      }};
    }}
    return {{metricValue: tile.metric_value || "—", metricClass: "", status: tile.status}};
  }}

  _renderMiniKpis(items, cols = 3) {{
    const cls = cols === 2 ? "tile-mini-kpis cols-2 mono" : "tile-mini-kpis mono";
    return `<div class="${{cls}}">` + items.map(it =>
      `<div><span>${{Formatters.esc(it.label)}}</span><b class="${{it.cls || ""}}">${{Formatters.esc(it.value)}}</b></div>`
    ).join("") + `</div>`;
  }}

  _renderMiniRows(rows) {{
    if (!rows || !rows.length) return "";
    return `<div class="tile-mini-list mono">` + rows.map(r =>
      `<div class="tile-mini-row"><span>${{Formatters.esc(r.left)}}</span><b class="${{r.cls || ""}}">${{Formatters.esc(r.right)}}</b></div>`
    ).join("") + `</div>`;
  }}

  _renderHeroExtra() {{
    const r = this.report || {{}};
    const fwd = (r.paper || {{}}).forward_iex || {{}};
    const eq = fwd.equity || [];
    const byName = Object.fromEntries(eq.map(e => [e.portfolio, e]));
    const cash = byName.cash || {{equity_cents: 100000}};
    const bh = byName.buy_hold || {{equity_cents: 100000}};
    const pending = (r.paper || {{}}).pending_intents || [];
    const stratIntent = pending.find(p => p.portfolio === "strategy");
    const nextLabel = stratIntent ? (stratIntent.target_long ? "BUY SPY" : "TO CASH") : "HOLD";
    const cohCount = ((r.cohort || {{}}).latest_equity || []).length;
    return `
      <div class="tile-hero-extra">
        <svg id="home-hero-svg" class="hero-chart" viewBox="0 0 420 96" preserveAspectRatio="none"></svg>
        ${{this._renderMiniKpis([
          {{label: "Safe Cash", value: Formatters.usd(cash.equity_cents), cls: "up"}},
          {{label: "Hold SPY", value: Formatters.usd(bh.equity_cents)}},
          {{label: "Next Move", value: nextLabel, cls: "warn"}},
        ])}}
        ${{this._renderMiniRows([
          {{left: "Latest Session", right: fwd.data_day || "—"}},
          {{left: "Completed Fills", right: `${{fwd.fills_count || 0}} · Cohort ${{cohCount ? cohCount + " Funds" : "Starts Mon"}}`}},
        ])}}
      </div>`;
  }}

  _renderTileBody(tile, isTradingHero) {{
    if (isTradingHero) return this._renderHeroExtra();
    const r = this.report || {{}};
    const key = tile.config && tile.config.hydrate;

    if (key === "watchlist") {{
      const rowsHtml = this.watchlist.length
        ? this.watchlist.map(w => {{
            const hasPrice = w.price_cents != null && w.price_cents > 0;
            const priceTxt = hasPrice ? Formatters.usd(w.price_cents) : (w.error ? "ERR" : "—");
            const bps = w.change_bps || 0;
            const pctTxt = hasPrice ? `${{bps >= 0 ? "+" : ""}}${{(bps / 100).toFixed(2)}}%` : "PENDING";
            const cls = !hasPrice ? "warn" : (bps >= 0 ? "up" : "dn");
            return `
              <div class="wl-row mono">
                <span class="wl-sym">${{Formatters.esc(w.symbol)}}<small>${{Formatters.esc(w.label || "")}}</small></span>
                <b>${{priceTxt}}</b>
                <span class="${{cls}}">${{pctTxt}}</span>
                <button class="wl-del" type="button" data-wl-del="${{Formatters.esc(w.symbol)}}" title="Remove">&times;</button>
              </div>`;
          }}).join("")
        : `<div class="tile-desc" style="padding:6px 0">Add any ticker below (e.g. AAPL, TSLA, BTC-USD).</div>`;
      return `
        <div class="wl-wrap">
          <form id="wl-add-form" class="wl-bar">
            <input id="wl-sym-input" class="wl-input" placeholder="+ TICKER (E.G. TSLA)" maxlength="12" autocomplete="off">
            <button class="tile-mini-btn" type="submit">ADD</button>
            <span class="caps mono" style="margin-left:2px">AUTO 1M</span>
          </form>
          <div id="wl-err" class="mono" style="color:var(--dn,#e55);font-size:11px;display:none;padding:2px 0"></div>
          <div class="wl-list">${{rowsHtml}}</div>
        </div>`;
    }}

    if (key === "lab") {{
      const lab = r.lab || {{}};
      const trials = lab.top_trials || [];
      const bestEx = trials.length ? Math.max(...trials.map(t => t.excess_vs_bh_cents || 0)) : 0;
      const minDd = trials.length ? Math.min(...trials.map(t => t.max_drawdown_bps || 0)) : 0;
      const top = trials.slice(0, 2).map(t => ({{
        left: t.trial,
        right: Formatters.usd(t.excess_vs_bh_cents || 0),
        cls: (t.excess_vs_bh_cents || 0) >= 0 ? "up" : "dn",
      }}));
      return this._renderMiniKpis([
        {{label: "Tests Run", value: String(lab.trials || 0)}},
        {{label: "Best vs Hold", value: Formatters.usd(bestEx), cls: bestEx >= 0 ? "up" : "dn"}},
        {{label: "Smallest Dip", value: `${{(minDd / 100).toFixed(2)}}%`}},
      ]) + this._renderMiniRows(top);
    }}

    if (key === "research") {{
      const res = r.research || {{}};
      const edgar = res.sec_edgar || {{}};
      const counts = res.item_counts || {{}};
      const aiSig = r.ai_signals || {{}};
      const filings = (edgar.recent_filings || []).slice(0, 2).map(f => ({{
        left: `${{f.symbol}} · ${{f.form}}`,
        right: Formatters.time(f.acceptance_utc || f.filing_date),
      }}));
      return this._renderMiniKpis([
        {{label: "SEC Filings", value: String(edgar.filings_count || 0), cls: "up"}},
        {{label: "Stock News", value: String(counts["Alpaca news"] || 0)}},
        {{label: "AI Signals", value: String(aiSig.count || 0), cls: "warn"}},
      ]) + this._renderMiniRows([
        ...filings,
        {{left: "AI Engine", right: ((this.state || {{}}).fit_oracle || {{}}).gemini_configured ? (((this.state || {{}}).fit_oracle || {{}}).model || "gemini-3.5-flash-lite") : "heuristic-v1", cls: ((this.state || {{}}).fit_oracle || {{}}).gemini_configured ? "up" : ""}},
      ]);
    }}

    if (key === "ops") {{
      const latest = (r.paper || {{}}).latest_run || {{}};
      const newsAge = ((r.research || {{}}).market_news || {{}}).age_hours;
      const stuck = ((r.paper || {{}}).unconfirmed_intents || []).length;
      const alerts = r.alerts || [];
      return this._renderMiniKpis([
        {{label: "Bot Run", value: Formatters.age(latest.age_hours)}},
        {{label: "News Check", value: Formatters.age(newsAge), cls: "up"}},
        {{label: "Stuck Orders", value: String(stuck), cls: stuck ? "dn" : "up"}},
      ]) + this._renderMiniRows([
        {{left: "Active Alerts", right: alerts.length ? `${{alerts.length}} ISSUE(S)` : "0 · HEALTHY", cls: alerts.length ? "dn" : "up"}},
        {{left: "Latest Status", right: (latest.status || "OK").toUpperCase()}},
      ]);
    }}

    if (tile.tile_id === "droplet-server") {{
      const srv = this.external.server || {{}};
      const up = srv.uptime_hours != null ? Formatters.age(srv.uptime_hours).replace(" ago", "") : "—";
      return this._renderMiniRows([
        {{left: "CPU Load (1m)", right: srv.load_1m != null ? String(srv.load_1m) : "—"}},
        {{left: "Disk Free", right: srv.disk_free_gb != null ? `${{srv.disk_free_gb}} GB` : "—"}},
        {{left: "Uptime · Port", right: `${{up}} · :8817`, cls: "up"}},
      ]);
    }}

    if (key === "macro") {{
      const mc = this.external.macro || {{}};
      const evs = (mc.upcoming || []).slice(0, 2).map(e => ({{left: e.event, right: e.date}}));
      return this._renderMiniRows([
        {{left: mc.ny_time || "NY Time", right: mc.countdown || "—", cls: mc.market_state === "OPEN" ? "up" : "warn"}},
        ...evs,
      ]);
    }}

    if (key === "github") {{
      const gh = this.external.github || {{}};
      const evs = (gh.events || []).slice(0, 2).map(e => ({{
        left: e.repo.split("/").pop() || e.repo,
        right: e.type,
      }}));
      return `
        <form id="gh-sync-form" class="wl-bar" style="margin-bottom:4px">
          <input id="gh-user-input" class="wl-input" value="${{Formatters.esc(gh.target || "")}}" placeholder="GITHUB USER">
          <button class="tile-mini-btn" type="submit">SET</button>
        </form>
        ${{evs.length ? this._renderMiniRows(evs) : `<div class="tile-desc">${{gh.error ? Formatters.esc(gh.error) : "Enter GitHub username & press Enter."}}</div>`}}`;
    }}

    if (key === "sports") {{
      const sp = this.external.sports || {{}};
      const rows = (sp.games || []).slice(0, 2).map(g => ({{
        left: `${{g.away}} ${{g.away_score}} @ ${{g.home}} ${{g.home_score}}`.trim(),
        right: g.odds || g.detail || g.state.toUpperCase(),
        cls: g.state === "in" ? "up" : "",
      }}));
      return `
        <div class="wl-bar" style="margin-bottom:4px">
          <button class="tile-mini-btn" type="button" data-sports-sync="nba">NBA</button>
          <button class="tile-mini-btn" type="button" data-sports-sync="nfl">NFL</button>
          <span class="caps mono" style="margin-left:auto">${{Formatters.esc(sp.league || "NBA")}}</span>
        </div>
        ${{rows.length ? this._renderMiniRows(rows) : `<div class="tile-desc">Click NBA or NFL to load scoreboard.</div>`}}`;
    }}

    if (key === "fit") {{
      const fs = this.fitSummary || {{}};
      const fg = this.fitGoals || {{}};
      const wkMin = fs.week_minutes ?? 0;
      const wkGoal = fg.weekly_minutes_goal || 150;
      const wkCnt = fs.week_workouts ?? 0;
      const wkTarget = fg.weekly_workouts_goal || 4;
      const wt = fs.latest_weight_lbs;
      const rec = fs.latest_recovery_pct;
      const hrv = fs.latest_hrv_ms;
      const midTile = rec != null
        ? {{
            label: "Recovery",
            value: `${{rec}}%` + (hrv != null ? ` · ${{Math.round(hrv)}}ms` : ""),
            cls: FitFormat.recoveryClass(rec),
          }}
        : (() => {{
            const delta = FitFormat.deltaInfo(fs.weight_delta_7d, wt, fg.target_weight_lbs);
            const wtVal = wt != null ? `${{wt}}lb` + (fs.weight_delta_7d != null ? ` (${{delta.text.replace(" lb", "")}})` : "") : "—";
            return {{label: "Weight (7d)", value: wtVal, cls: delta.cls}};
          }})();
      const streak = fs.current_streak_days ?? 0;
      const last = fs.latest_workout;
      const wkStr = fs.week_strength_workouts ?? 0;
      const wkStrGoal = fg.weekly_strength_goal || 3;
      const sleepTxt = fs.avg_sleep_7d != null ? `${{fs.avg_sleep_7d}}h` : "—";
      const bedTxt = fs.avg_bedtime_7d ? ` · Bed ${{fs.avg_bedtime_7d}}` : "";
      const wtTxt = wt != null ? ` · ${{wt}}lb` : "";
      return (
        FitFormat.progressBar(fs.week_goal_pct || 0, wkMin >= wkGoal) +
        this._renderMiniKpis([
          {{label: "This Week", value: `${{wkCnt}}/${{wkTarget}} · ${{wkMin}}m`, cls: wkMin >= wkGoal ? "up" : "warn"}},
          midTile,
          {{label: "Lift / Streak", value: `${{wkStr}}/${{wkStrGoal}} · ${{streak}}d`, cls: wkStr >= wkStrGoal ? "up" : ""}},
        ]) +
        this._renderMiniRows([
          {{left: "Latest Workout", right: last ? `${{last.activity}} · ${{last.duration_min}}m (${{last.log_date}})` : "No workouts yet"}},
          {{left: "7d Sleep & Wt", right: `${{sleepTxt}}${{bedTxt}}${{wtTxt}}`}},
        ])
      );
    }}

    if (key === "device") {{
      const devId = (tile.config && tile.config.device_id) || "";
      const dev = (this.devices || []).find(d => d.device_id === devId);
      if (!dev) return `<p class="tile-desc">${{Formatters.esc(tile.detail_text || "Waiting for device heartbeat.")}}</p>`;
      const gpuTxt = dev.gpu_name ? `${{dev.gpu_name.replace("NVIDIA GeForce ", "")}} · ${{dev.gpu_util_pct ?? 0}}% (${{dev.gpu_temp_c ?? "—"}}°C)` : "Integrated GPU";
      const procs = (dev.top_processes || []).slice(0, 2).map(p => p.name).join(", ") || "idle";
      return this._renderMiniRows([
        {{left: dev.hostname || devId, right: dev.online ? "ONLINE" : (dev.last_seen_label || "OFFLINE"), cls: dev.online ? "up" : ""}},
        {{left: "GPU", right: gpuTxt}},
        {{left: "Top", right: procs}},
      ]);
    }}

    if (tile.tile_id === "ssh-tunnel-net") {{
      return this._renderMiniRows([
        {{left: "Transport", right: "HTTPS"}},
        {{left: "Access", right: "TAILNET ONLY"}},
      ]);
    }}

    const description = `<p class="tile-desc">${{Formatters.esc(tile.detail_text || "No description.")}}</p>`;
    if (tile.tile_id === "os-notes") {{
      return `<section class="quick-inbox"><strong>Quick Inbox</strong>
        <form><input aria-label="New inbox note" placeholder="Capture a note" required><button class="tile-mini-btn">Add</button></form>
        <div role="status">Loading...</div>${{description}}</section>`;
    }}
    return description;
  }}

  update(consoleState, report) {{
    this.state = consoleState || {{}};
    this.tiles = (consoleState && consoleState.tiles) || [];
    this.watchlist = (consoleState && consoleState.watchlist) || [];
    this.external = (consoleState && consoleState.external) || {{}};
    this.devices = (consoleState && consoleState.devices) || [];
    this.fitLogs = (consoleState && consoleState.fit_logs) || [];
    this.fitGoals = (consoleState && consoleState.fit_goals) || {{}};
    this.fitSummary = (consoleState && consoleState.fit_summary) || {{}};
    this.report = report || this.report;
    this.render();
  }}

  render() {{
    const isFiltered = this.activeCat !== "all";
    this.gridEl.classList.toggle("filtered", isFiltered);
    const visible = isFiltered
      ? this.tiles.filter(t => t.category === this.activeCat)
      : this.tiles;

    const draft = this.gridEl.querySelector(".quick-inbox input");
    const editing = draft && document.activeElement === draft;
    if (draft) this.inboxDraft = draft.value;
    this.gridEl.innerHTML = visible.map(t => {{
      const live = this._liveOverlay(t);
      const span = (t.config && t.config.span) || DEFAULT_SPANS[t.tile_id] || "1x1";
      const spanCls = isFiltered ? "" : (span === "2x2" ? "span-2x2" : span === "2x1" ? "span-2x1" : "");
      const navHint = t.target_page && ({{external_link: "OPEN &rarr;", internal_page: "PAGE &rarr;"}}[t.kind] || "");
      const isTradingHero = !isFiltered && span === "2x2" && t.tile_id === "trading-bot";
      return `
        <article class="tile ${{t.pinned ? "pinned" : ""}} ${{spanCls}}" data-tile-id="${{Formatters.esc(t.tile_id)}}">
          <div>
            <div class="tile-top">
              <span class="tile-cat mono">${{Formatters.esc(t.category)}}</span>
              <span class="tile-badge mono ${{Formatters.esc(live.status)}}">${{Formatters.esc(live.status)}}</span>
            </div>
            <h2 class="tile-title">${{Formatters.esc(t.title)}}</h2>
            <div class="tile-sub mono">${{Formatters.esc(t.subtitle || "—")}}</div>
          </div>
          <div class="tile-metric">
            <span class="caps">${{Formatters.esc(live.metricLabel || t.metric_label || "Status")}}</span>
            <b class="mono ${{live.metricClass}}">${{Formatters.esc(live.metricValue)}}</b>
          </div>
          ${{this._renderTileBody(t, isTradingHero)}}
          <div class="tile-foot mono">
            <span>${{Formatters.esc(t.storage_label)}} · ${{Formatters.esc(t.schedule_label)}}</span>
            <div class="tile-actions">
              <button class="tile-mini-btn" type="button" data-edit-tile="${{Formatters.esc(t.tile_id)}}">EDIT</button>
              ${{navHint ? `<span style="color:var(--amber)">${{navHint}}</span>` : ""}}
            </div>
          </div>
        </article>`;
    }}).join("");

    const input = this.gridEl.querySelector(".quick-inbox input");
    if (input) {{
      input.value = this.inboxDraft || "";
      if (editing) input.focus({{preventScroll:true}});
    }}
    this.loadInbox();
    const heroSvg = document.getElementById("home-hero-svg");
    if (heroSvg) {{
      const hist = (((this.report || {{}}).paper || {{}}).forward_iex || {{}}).equity_history || [];
      SvgChartRenderer.renderEquity(heroSvg, hist, 420, 96);
    }}
  }}
}}

class FitClientAnalytics {{
  static shiftDate(iso, deltaDays) {{
    if (!iso) return "";
    const ms = Date.parse(iso.slice(0, 10) + "T00:00:00Z");
    if (isNaN(ms)) return iso;
    return new Date(ms + deltaDays * 86400000).toISOString().slice(0, 10);
  }}

  static weekStart(iso) {{
    if (!iso) return "";
    const d = new Date(iso.slice(0, 10) + "T00:00:00Z");
    if (isNaN(d.getTime())) return iso;
    const dow = (d.getUTCDay() + 6) % 7; // Monday = 0
    d.setUTCDate(d.getUTCDate() - dow);
    return d.toISOString().slice(0, 10);
  }}

  static isWorkoutRow(r) {{
    const kind = (r.entry_kind || "workout").toLowerCase();
    if (kind !== "workout" && kind !== "both") return false;
    const cat = (r.category || "other").toLowerCase();
    return (Number(r.duration_min || 0) > 0 || Number(r.calories || 0) > 0 ||
      r.sets != null || r.reps != null || r.distance_mi != null || cat !== "metrics");
  }}

  static computeMixes(logs, fromDate, toDate, showUnlabeled) {{
    const catMins = Object.create(null);
    const catSess = Object.create(null);
    const actMap = new Map();
    let totalMinutes = 0;
    let totalSessions = 0;
    let unlabeledSess = 0;
    let unlabeledMins = 0;

    for (const r of (logs || [])) {{
      if (!FitClientAnalytics.isWorkoutRow(r)) continue;
      const dt = (r.log_date || "").slice(0, 10);
      if (!dt) continue;
      if (fromDate && dt < fromDate) continue;
      if (toDate && dt > toDate) continue;
      const dur = Number(r.duration_min || 0);
      const cal = Number(r.calories || 0);
      const cat = (r.category || "other").toLowerCase();
      const act = (r.activity || "Workout").trim() || "Workout";
      catMins[cat] = (catMins[cat] || 0) + dur;
      catSess[cat] = (catSess[cat] || 0) + 1;
      totalMinutes += dur;
      totalSessions += 1;
      if (act.toLowerCase() === "activity") {{
        unlabeledSess += 1;
        unlabeledMins += dur;
      }} else {{
        const key = act + "||" + cat;
        let item = actMap.get(key);
        if (!item) {{
          item = {{activity: act, category: cat, sessions: 0, minutes: 0, calories: 0}};
          actMap.set(key, item);
        }}
        item.sessions += 1;
        item.minutes += dur;
        item.calories += cal;
      }}
    }}

    const categories = Object.keys(catMins).map(cat => ({{
      category: cat,
      sessions: catSess[cat],
      minutes: catMins[cat],
      pct: totalMinutes ? Number(((catMins[cat] / totalMinutes) * 100).toFixed(1)) : 0,
    }}));
    const activities = Array.from(actMap.values()).map(it => ({{
      ...it,
      pct: totalMinutes ? Number(((it.minutes / totalMinutes) * 100).toFixed(1)) : 0,
    }}));
    if (showUnlabeled && unlabeledSess > 0) {{
      activities.push({{
        activity: "Activity (Unlabeled WHOOP)",
        category: "other",
        sessions: unlabeledSess,
        minutes: unlabeledMins,
        calories: 0,
        pct: totalMinutes ? Number(((unlabeledMins / totalMinutes) * 100).toFixed(1)) : 0,
        rawActivity: "Activity",
      }});
    }}
    const unlabeledOther = {{
      sessions: unlabeledSess,
      minutes: unlabeledMins,
      pct: totalMinutes ? Number(((unlabeledMins / totalMinutes) * 100).toFixed(1)) : 0,
    }};
    return {{totalMinutes, totalSessions, categories, activities, unlabeledOther}};
  }}

  static buildRecoverySeries(logs, fallbackSeries, fromDate, toDate) {{
    if (!logs || !logs.length) {{
      return (fallbackSeries || []).filter(p => (!fromDate || p.date >= fromDate) && (!toDate || p.date <= toDate));
    }}
    const ordered = [...logs].sort((a, b) => (a.log_date || "").localeCompare(b.log_date || "") || ((a.id || 0) - (b.id || 0)));
    const byDay = new Map();
    for (const r of ordered) {{
      const dt = (r.log_date || "").slice(0, 10);
      if (!dt) continue;
      if (fromDate && dt < fromDate) continue;
      if (toDate && dt > toDate) continue;
      const kind = (r.entry_kind || "workout").toLowerCase();
      const isNap = (r.activity || "").toLowerCase().includes("nap");
      const hasBio = r.recovery_pct != null || r.hrv_ms != null || r.rhr_bpm != null ||
        (r.strain != null && kind === "metric") || r.sleep_hours != null;
      if (!hasBio) continue;
      let cur = byDay.get(dt);
      if (!cur) {{
        cur = {{date: dt, recovery_pct: null, hrv_ms: null, rhr_bpm: null, strain: null, sleep_hours: null, sleep_onset: "", wake_onset: "", sleep_consistency_pct: null}};
        byDay.set(dt, cur);
      }}
      if (r.recovery_pct != null) cur.recovery_pct = Number(r.recovery_pct);
      if (r.hrv_ms != null) cur.hrv_ms = Number(r.hrv_ms);
      if (r.rhr_bpm != null) cur.rhr_bpm = Number(r.rhr_bpm);
      if (r.strain != null && kind === "metric") cur.strain = Math.max(cur.strain ?? 0, Number(r.strain));
      if (r.sleep_hours != null) {{
        cur.sleep_hours = isNap
          ? Number(((cur.sleep_hours || 0) + Number(r.sleep_hours)).toFixed(2))
          : Math.max(cur.sleep_hours || 0, Number(r.sleep_hours));
      }}
      if (!isNap) {{
        if (r.sleep_onset) cur.sleep_onset = r.sleep_onset;
        if (r.wake_onset) cur.wake_onset = r.wake_onset;
        if (r.sleep_consistency_pct != null) cur.sleep_consistency_pct = Number(r.sleep_consistency_pct);
      }}
    }}
    return Array.from(byDay.values()).sort((a, b) => a.date.localeCompare(b.date));
  }}

  static buildWeightSeries(logs, fallbackSeries, fromDate, toDate, scopeOnly) {{
    let base = [];
    if (logs && logs.length) {{
      const ordered = [...logs].filter(r => r.weight_lbs != null)
        .sort((a, b) => (a.log_date || "").localeCompare(b.log_date || "") || ((a.id || 0) - (b.id || 0)));
      const byDay = new Map();
      for (const r of ordered) {{
        const dt = (r.log_date || "").slice(0, 10);
        if (dt) byDay.set(dt, {{id: r.id, date: dt, weight_lbs: Number(r.weight_lbs), notes: r.notes || ""}});
      }}
      const days = Array.from(byDay.values()).sort((a, b) => a.date.localeCompare(b.date));
      days.forEach((pt, idx) => {{
        const winStart = FitClientAnalytics.shiftDate(pt.date, -6);
        const vals = days.slice(0, idx + 1).filter(x => x.date >= winStart).map(x => x.weight_lbs);
        const rolling = Number((vals.reduce((s, x) => s + x, 0) / vals.length).toFixed(1));
        const prevMs = idx > 0 ? Date.parse(days[idx - 1].date + "T00:00:00Z") : 0;
        const curMs = Date.parse(pt.date + "T00:00:00Z");
        const gapDays = idx > 0 && !isNaN(prevMs) && !isNaN(curMs) ? Math.round((curMs - prevMs) / 86400000) : 0;
        base.push({{...pt, rolling_lbs: rolling, gap_days: gapDays}});
      }});
    }} else {{
      base = [...(fallbackSeries || [])];
    }}
    if (!scopeOnly || (!fromDate && !toDate)) return base;
    const zoomed = base.filter(p => (!fromDate || p.date >= fromDate) && (!toDate || p.date <= toDate));
    zoomed.forEach((pt, idx) => {{
      if (idx === 0) {{ pt.gap_days = 0; return; }}
      const prevMs = Date.parse(zoomed[idx - 1].date + "T00:00:00Z");
      const curMs = Date.parse(pt.date + "T00:00:00Z");
      pt.gap_days = !isNaN(prevMs) && !isNaN(curMs) ? Math.round((curMs - prevMs) / 86400000) : 0;
    }});
    return zoomed;
  }}

  static buildWeeklySeries(logs, goals, anchorDate, weeksCount, catFilter, actFilter) {{
    const endIso = anchorDate || new Date().toISOString().slice(0, 10);
    const curWs = FitClientAnalytics.weekStart(endIso);
    const buckets = new Map();
    const out = [];
    for (let off = weeksCount - 1; off >= 0; off--) {{
      const ws = FitClientAnalytics.shiftDate(curWs, -7 * off);
      const we = FitClientAnalytics.shiftDate(ws, 6);
      const parts = ws.split("-");
      const row = {{
        week_start: ws,
        week_end: we,
        label: parts.length === 3 ? `${{parts[1]}}/${{parts[2]}}` : ws,
        minutes: 0,
        workouts: 0,
        calories: 0,
        goal_minutes: goals?.weekly_minutes_goal || 150,
      }};
      buckets.set(ws, row);
      out.push(row);
    }}
    for (const r of (logs || [])) {{
      if (!FitClientAnalytics.isWorkoutRow(r)) continue;
      if (catFilter && !["all", "workout", "metric"].includes(catFilter) && (r.category || "other") !== catFilter) continue;
      if (actFilter && (r.activity || "").trim() !== actFilter) continue;
      const dt = (r.log_date || "").slice(0, 10);
      const ws = FitClientAnalytics.weekStart(dt);
      const b = buckets.get(ws);
      if (!b) continue;
      b.workouts += 1;
      b.minutes += Number(r.duration_min || 0);
      b.calories += Number(r.calories || 0);
    }}
    return out;
  }}
}}

class FitOracleHud {{
  constructor(fitDash) {{
    this.fitDash = fitDash;
    this.hud = document.getElementById("fit-oracle-hud");
    this.toggleBtn = document.getElementById("fit-oracle-open-btn");
    this.snipBtn = document.getElementById("fit-oracle-snip-btn");
    this.outEl = document.getElementById("fit-oracle-out");
    this.inputEl = document.getElementById("fit-oracle-input");
    this.eyeEl = document.getElementById("fit-oracle-eye");
    this.topEye = document.getElementById("fit-top-eye");
    this.scopeMode = "top12";
    this.lockedIds = new Set();
    this.lastAnchorId = null;
    this.highlightedText = "";
    this._pendingSnippet = "";
    this._pendingSelIds = [];
    this._bindEvents();
  }}

  open(focusInput = false, autoScan = false) {{
    this.hud?.classList.add("open");
    this.toggleBtn?.classList.add("active");
    this._syncLockMeta();
    if (autoScan) this.ask(this.inputEl?.value || "");
    else if (focusInput && window.innerWidth > 768) setTimeout(() => this.inputEl?.focus(), 40);
  }}

  toggle() {{
    if (this.hud?.classList.contains("open")) {{
      this.close();
    }} else {{
      const oracleInfo = ((this.fitDash.getState() || {{}}).fit_oracle) || {{}};
      this.open(false, !oracleInfo.gemini_configured);
    }}
  }}

  close() {{
    this.hud?.classList.remove("open");
    this.toggleBtn?.classList.remove("active");
  }}

  clearLock() {{
    this.lockedIds.clear();
    this.lastAnchorId = null;
    this.highlightedText = "";
    this._pendingSnippet = "";
    this._pendingSelIds = [];
    if (this.scopeMode === "picked") this.scopeMode = "top12";
    this._syncLockMeta();
    this.fitDash._renderHistory();
  }}

  toggleRow(rowId, shiftKey, visibleOrderedIds) {{
    const idNum = Number(rowId);
    if (!idNum) return;
    if (shiftKey && this.lastAnchorId && visibleOrderedIds && visibleOrderedIds.length) {{
      const i1 = visibleOrderedIds.indexOf(this.lastAnchorId);
      const i2 = visibleOrderedIds.indexOf(idNum);
      if (i1 !== -1 && i2 !== -1) {{
        const lo = Math.min(i1, i2), hi = Math.max(i1, i2);
        for (let i = lo; i <= hi; i++) this.lockedIds.add(visibleOrderedIds[i]);
      }} else {{
        this.lockedIds.add(idNum);
      }}
    }} else if (this.lockedIds.has(idNum)) {{
      this.lockedIds.delete(idNum);
    }} else {{
      this.lockedIds.add(idNum);
    }}
    this.lastAnchorId = idNum;
    if (this.lockedIds.size > 0) {{
      this.scopeMode = "picked";
      this.hud?.classList.add("open");
      this.toggleBtn?.classList.add("active");
    }} else if (this.scopeMode === "picked") {{
      this.scopeMode = "top12";
    }}
    this._syncLockMeta();
    this.fitDash._renderHistory();
  }}

  lockIds(ids, highlightText = "", openHud = true) {{
    const list = (ids || []).slice(0, 2500).map(Number).filter(Boolean);
    this.lockedIds = new Set(list);
    this.highlightedText = highlightText || "";
    this.scopeMode = list.length > 0 ? "picked" : "view";
    this._syncLockMeta();
    this.fitDash._renderHistory();
    if (openHud) this.open(false, true);
  }}

  _captureSelection() {{
    const view = document.getElementById("view-fit-dash");
    if (!view || !view.classList.contains("active")) return;
    const sel = window.getSelection ? window.getSelection() : null;
    if (!sel || sel.isCollapsed || !sel.rangeCount) return;
    const txt = sel.toString().trim();
    if (txt.length < 8) return;
    const range = sel.getRangeAt(0);
    if (!view.contains(range.commonAncestorContainer)) return;

    const matchedIds = [];
    document.querySelectorAll("#t5-logs tbody tr").forEach(tr => {{
      try {{
        if (sel.containsNode(tr, true)) {{
          const btn = tr.querySelector("[data-fit-lock]");
          if (btn) matchedIds.push(Number(btn.dataset.fitLock));
        }}
      }} catch {{}}
    }});
    this._pendingSnippet = txt.slice(0, 3000);
    this._pendingSelIds = matchedIds.filter(Boolean);
    if (this.snipBtn) {{
      this.snipBtn.style.display = "inline-flex";
      this.snipBtn.textContent = this._pendingSelIds.length
        ? `\u25C8 ASK ABOUT HIGHLIGHT (${{this._pendingSelIds.length}} ROWS)`
        : `\u25C8 ASK ABOUT HIGHLIGHT`;
    }}
  }}

  _resolveTargetIds() {{
    const vis = this.fitDash._currentVisibleRows || [];
    if (this.scopeMode === "picked" && this.lockedIds.size > 0) return Array.from(this.lockedIds).slice(0, 2500);
    if (this.scopeMode === "view") return vis.slice(0, 2500).map(r => r.id);
    if (this.scopeMode === "all") return [];
    return vis.slice(0, 12).map(r => r.id);
  }}

  _syncLockMeta() {{
    const nVis = (this.fitDash._currentVisibleRows || []).length;
    const allCount = ((this.fitDash.getState() || {{}}).fit_logs || []).length;
    const nPick = this.lockedIds.size;
    const viewPill = document.getElementById("fit-oracle-view-pill");
    if (viewPill) viewPill.textContent = `FILTERED (${{Math.min(2500, nVis)}})`;
    const allPill = document.getElementById("fit-oracle-all-pill");
    if (allPill) allPill.textContent = `ALL DATA (${{Math.min(2500, allCount)}})`;
    const pickPill = document.getElementById("fit-oracle-pick-pill");
    if (pickPill) {{
      pickPill.textContent = `CHECKED (${{nPick}})`;
      pickPill.disabled = nPick === 0;
    }}
    const clrBtn = document.getElementById("fit-oracle-clear-lock");
    if (clrBtn) clrBtn.style.display = (nPick > 0 || this.highlightedText) ? "inline-flex" : "none";

    document.querySelectorAll("[data-oracle-scope]").forEach(b => {{
      b.classList.toggle("active", b.dataset.oracleScope === this.scopeMode);
    }});

    const oracleInfo = ((this.fitDash.getState() || {{}}).fit_oracle) || {{}};
    const engEl = document.getElementById("fit-oracle-engine");
    if (engEl) {{
      engEl.textContent = oracleInfo.gemini_configured ? `GEMINI AI READY` : "BUILT-IN SUMMARY";
      engEl.style.color = oracleInfo.gemini_configured ? "var(--green)" : "var(--dim)";
    }}
  }}

  _bindEvents() {{
    this.toggleBtn?.addEventListener("click", () => this.toggle());
    document.getElementById("fit-oracle-close-btn")?.addEventListener("click", () => this.close());
    document.getElementById("fit-oracle-clear-lock")?.addEventListener("click", () => this.clearLock());

    document.getElementById("fit-oracle-scope-seg")?.addEventListener("click", e => {{
      const btn = e.target.closest("[data-oracle-scope]");
      if (!btn || btn.disabled) return;
      this.scopeMode = btn.dataset.oracleScope;
      this._syncLockMeta();
      this.ask(this.inputEl?.value || "");
    }});

    document.getElementById("fit-oracle-presets")?.addEventListener("click", e => {{
      const btn = e.target.closest("[data-oracle-prompt]");
      if (!btn) return;
      if (this.inputEl) this.inputEl.value = btn.dataset.oraclePrompt;
      this.ask(btn.dataset.oraclePrompt);
    }});

    document.getElementById("fit-oracle-form")?.addEventListener("submit", e => {{
      e.preventDefault();
      this.ask(this.inputEl?.value || "");
    }});

    let selTimer = null;
    ["mouseup", "keyup"].forEach(evt => {{
      document.addEventListener(evt, () => {{
        clearTimeout(selTimer);
        selTimer = setTimeout(() => this._captureSelection(), 80);
      }});
    }});

    this.snipBtn?.addEventListener("click", () => {{
      const snip = this._pendingSnippet || "";
      const ids = this._pendingSelIds && this._pendingSelIds.length
        ? this._pendingSelIds
        : this._resolveTargetIds();
      this.snipBtn.style.display = "none";
      this.lockIds(ids, snip, true);
    }});
  }}

  async ask(question) {{
    const q = (question || "").trim() || "How am I doing lately, how is sleep affecting recovery, and what should I focus on next?";
    const targetIds = this._resolveTargetIds();
    const bounds = this.fitDash._resolveBounds();
    const allCount = ((this.fitDash.getState() || {{}}).fit_logs || []).length;
    const scanCount = this.scopeMode === "all" ? Math.min(2500, allCount) : targetIds.length;

    this.hud?.classList.add("open");
    this.toggleBtn?.classList.add("active");
    this.eyeEl?.classList.add("scanning");
    this.topEye?.classList.add("scanning");
    if (this.outEl) {{
      this.outEl.innerHTML = `<div class="oracle-scan"></div><div class="caps" style="color:var(--amber)">Checking ${{scanCount}} entries (${{Formatters.esc(bounds.label)}})...</div>`;
    }}

    const askBtn = this.panel?.querySelector("button[type='submit']");
    const askOrig = askBtn ? askBtn.textContent : "";
    if (askBtn) {{ askBtn.disabled = true; askBtn.textContent = "Thinking..."; }}
    try {{
      const resp = await fetch("/console/fit/ask", {{
        method: "POST",
        headers: {{"Content-Type": "application/json"}},
        body: JSON.stringify({{
          question: q,
          selected_ids: targetIds,
          selection_text: this.highlightedText,
          filter_context: {{
            scope_mode: this.scopeMode,
            window: bounds.label,
            from: bounds.from,
            to: bounds.to,
            category: this.fitDash.actCatFilter,
            activity: this.fitDash.actFilter,
            quick_chip: this.fitDash.quickChip,
          }},
        }}),
      }});
      const data = await resp.json();
      if (!resp.ok || !data.ok) throw new Error(data.error || "Could not summarize entries");

      const cards = data.cards || [];
      const cardsHtml = cards.length
        ? `<div class="oracle-cards">${{cards.map(c => `<div class="oracle-card"><span class="caps">${{Formatters.esc(c.label)}}</span><b class="${{Formatters.esc(c.cls || "")}}">${{Formatters.esc(c.value)}}</b><small>${{Formatters.esc(c.sub)}}</small></div>`).join("")}}</div>`
        : "";
      const bulletsHtml = (data.bullets || []).length
        ? `<ul class="oracle-bullets">${{data.bullets.map(b => `<li>${{Formatters.esc(b)}}</li>`).join("")}}</ul>`
        : "";
      const costTxt = data.cost_microcents ? ` · $${{(data.cost_microcents / 1000000).toFixed(5)}}` : "";
      this.outEl.innerHTML =
        cardsHtml +
        `<div class="oracle-signal">${{Formatters.esc(data.headline || "Summary ready.")}}</div>` +
        bulletsHtml +
        (data.directive ? `<div class="oracle-directive"><b>TAKEAWAY:</b> ${{Formatters.esc(data.directive)}}</div>` : "") +
        `<div style="display:flex;flex-wrap:wrap;justify-content:space-between;gap:8px;font-size:9.5px;color:var(--dim)">` +
          `<span>${{Formatters.esc(data.backend === "gemini" ? "Gemini AI" : "Built-in Summary")}} · ${{data.latency_ms || 0}}ms${{costTxt}}</span>` +
          `<span>${{Formatters.esc(data.note || "")}}</span>` +
        `</div>`;
    }} catch (err) {{
      if (this.outEl) {{
        this.outEl.innerHTML = `<div class="dn">Could not reach assistant: ${{Formatters.esc(err.message)}}</div>`;
      }}
    }} finally {{
      if (askBtn) {{ askBtn.disabled = false; askBtn.textContent = askOrig; }}
      this.eyeEl?.classList.remove("scanning");
      this.topEye?.classList.remove("scanning");
    }}
  }}
}}

class FitDashboardController {{
  constructor(getState, onStateUpdate) {{
    this.getState = getState;
    this.onStateUpdate = onStateUpdate;
    this.mode = "workout";
    this.dateRange = "30";
    this.dateFrom = "";
    this.dateTo = "";
    this.quickChip = "";
    this.recMetric = "recovery";
    this.recShowStrain = true;
    this.pinnedCycleDate = "";
    this.wtScope = "all";
    this.wtShowRolling = true;
    this.pinnedWeightDate = "";
    this.wkSpan = 8;
    this.wkMetric = "minutes";
    this.pinnedWeekStart = "";
    this.catSortKey = "minutes";
    this.catSortDir = "desc";
    this.actViewMode = "ranked";
    this.actCatFilter = "all";
    this.actFilter = "";
    this.actSortKey = "minutes";
    this.actSortDir = "desc";
    this.actSearch = "";
    this.tableSortKey = "log_date";
    this.tableSortDir = "desc";
    this.showUnlabeledOther = false;
    this.showAllRows = false;
    this.pendingZipBase64 = "";
    this._currentVisibleRows = [];
    this.entryBackdrop = document.getElementById("fit-entry-modal-backdrop");
    this.goalsBackdrop = document.getElementById("fit-goals-modal-backdrop");
    this.importBackdrop = document.getElementById("fit-import-modal-backdrop");
    this.oracle = new FitOracleHud(this);
    this._bindEvents();
    this._setDefaultDate();
    this._setMode("workout");
  }}

  _todayStr() {{
    const now = new Date();
    const y = now.getFullYear();
    const m = String(now.getMonth() + 1).padStart(2, "0");
    const d = String(now.getDate()).padStart(2, "0");
    return `${{y}}-${{m}}-${{d}}`;
  }}

  _setDefaultDate() {{
    const dateEl = document.getElementById("fit-date");
    if (dateEl && !dateEl.value) dateEl.value = this._todayStr();
  }}

  openEntryModal(mode = "workout", reset = true) {{
    if (reset) this._resetForm();
    this._setMode(mode);
    this.entryBackdrop?.classList.add("open");
  }}

  closeEntryModal() {{
    this.entryBackdrop?.classList.remove("open");
  }}

  openGoalsModal() {{
    this._syncGoalsInputs((this.getState() || {{}}).fit_goals || {{}}, true);
    this.goalsBackdrop?.classList.add("open");
  }}

  _setMode(mode) {{
    this.mode = mode === "weights" ? "metric" : mode;
    document.querySelectorAll("[data-fit-mode]").forEach(btn => {{
      btn.classList.toggle("active", btn.dataset.fitMode === this.mode);
    }});

    const kindEl = document.getElementById("fit-kind");
    if (kindEl) kindEl.value = this.mode;
    const isMetricOnly = this.mode === "metric";
    document.querySelectorAll(".fit-wk-only").forEach(el => {{
      el.style.display = isMetricOnly ? "none" : "flex";
    }});
    const actEl = document.getElementById("fit-activity");
    const catEl = document.getElementById("fit-cat");
    const durEl = document.getElementById("fit-dur");
    if (isMetricOnly) {{
      if (actEl) {{
        actEl.required = false;
        actEl.placeholder = "Weight Check-In (optional)";
      }}
      if (catEl) catEl.value = "metrics";
      if (durEl && !document.getElementById("fit-edit-id")?.value) durEl.value = "0";
    }} else {{
      if (actEl) {{
        actEl.required = true;
        actEl.placeholder = "e.g. Soccer, Weightlifting, Basketball, 5K Run";
      }}
      if (catEl && catEl.value === "metrics") catEl.value = "sport";
      if (durEl && !document.getElementById("fit-edit-id")?.value && durEl.value === "0") durEl.value = "45";
    }}
  }}

  _setMsg(elId, text, cls = "") {{
    const el = document.getElementById(elId);
    if (!el) return;
    el.textContent = text;
    el.className = "mono " + cls;
  }}

  _resetForm() {{
    const editEl = document.getElementById("fit-edit-id");
    if (editEl) editEl.value = "";
    document.getElementById("fit-form-title").textContent = "Log Workout or Biometrics";
    document.getElementById("fit-submit-btn").textContent = "LOG ENTRY";
    document.getElementById("fit-date").value = this._todayStr();
    ["fit-activity", "fit-sets", "fit-reps", "fit-load", "fit-dist", "fit-wt", "fit-bf", "fit-sleep", "fit-steps", "fit-rec", "fit-hrv", "fit-rhr", "fit-strain", "fit-notes"].forEach(id => {{
      const el = document.getElementById(id);
      if (el) el.value = "";
    }});
    document.getElementById("fit-cal").value = "0";
    document.getElementById("fit-dur").value = this.mode === "metric" ? "0" : "45";
    this._setMsg("fit-form-msg", "Ready");
  }}

  _startEdit(entry) {{
    if (!entry) return;
    document.getElementById("fit-edit-id").value = String(entry.id);
    document.getElementById("fit-form-title").textContent = `Edit Entry · ${{entry.log_date}}`;
    document.getElementById("fit-submit-btn").textContent = "SAVE CHANGES";
    this._setMode(entry.entry_kind || "workout");
    document.getElementById("fit-date").value = entry.log_date || this._todayStr();
    document.getElementById("fit-cat").value = entry.category || "other";
    document.getElementById("fit-activity").value = entry.activity || "";
    document.getElementById("fit-dur").value = entry.duration_min ?? 0;
    document.getElementById("fit-cal").value = entry.calories ?? 0;
    document.getElementById("fit-sets").value = entry.sets ?? "";
    document.getElementById("fit-reps").value = entry.reps ?? "";
    document.getElementById("fit-load").value = entry.load_lbs ?? "";
    document.getElementById("fit-dist").value = entry.distance_mi ?? "";
    document.getElementById("fit-wt").value = entry.weight_lbs ?? "";
    document.getElementById("fit-bf").value = entry.body_fat_pct ?? "";
    document.getElementById("fit-sleep").value = entry.sleep_hours ?? "";
    document.getElementById("fit-steps").value = entry.steps ?? "";
    document.getElementById("fit-rec").value = entry.recovery_pct ?? "";
    document.getElementById("fit-hrv").value = entry.hrv_ms ?? "";
    document.getElementById("fit-rhr").value = entry.rhr_bpm ?? "";
    document.getElementById("fit-strain").value = entry.strain ?? "";
    document.getElementById("fit-notes").value = entry.notes || "";
    this._setMsg("fit-form-msg", `Editing #${{entry.id}}`, "warn");
    this.entryBackdrop?.classList.add("open");
  }}

  _collectEntryPayload() {{
    const numOrNull = id => {{
      const v = document.getElementById(id)?.value;
      return v === "" || v == null ? null : Number(v);
    }};
    const editId = document.getElementById("fit-edit-id")?.value;
    return {{
      id: editId ? Number(editId) : undefined,
      log_date: document.getElementById("fit-date").value,
      entry_kind: document.getElementById("fit-kind").value || this.mode,
      category: document.getElementById("fit-cat").value,
      activity: document.getElementById("fit-activity").value.trim(),
      duration_min: Number(document.getElementById("fit-dur").value || 0),
      calories: Number(document.getElementById("fit-cal").value || 0),
      sets: numOrNull("fit-sets"),
      reps: numOrNull("fit-reps"),
      load_lbs: numOrNull("fit-load"),
      distance_mi: numOrNull("fit-dist"),
      weight_lbs: numOrNull("fit-wt"),
      body_fat_pct: numOrNull("fit-bf"),
      sleep_hours: numOrNull("fit-sleep"),
      steps: numOrNull("fit-steps"),
      recovery_pct: numOrNull("fit-rec"),
      hrv_ms: numOrNull("fit-hrv"),
      rhr_bpm: numOrNull("fit-rhr"),
      strain: numOrNull("fit-strain"),
      notes: document.getElementById("fit-notes").value.trim(),
    }};
  }}

  _applyGoalPreset(preset) {{
    const b = ((this.getState() || {{}}).fit_summary || {{}}).baseline_90d || {{}};
    const setVals = (wkMin, wkCnt, wkStr, steps, sleep, bedtime) => {{
      document.getElementById("goal-wk-min").value = wkMin;
      document.getElementById("goal-wk-cnt").value = wkCnt;
      document.getElementById("goal-wk-str").value = wkStr;
      document.getElementById("goal-steps").value = steps;
      document.getElementById("goal-sleep").value = sleep;
      document.getElementById("goal-bedtime").value = bedtime;
    }};
    if (preset === "finals") setVals(270, 5, 3, 8000, 7.75, "00:00");
    else if (preset === "winter") setVals(330, 6, 4, 9000, 8.0, "23:45");
    else if (preset === "athletic") setVals(480, 7, 4, 10000, 8.0, "23:30");
    else if (preset === "baseline") {{
      const baseMin = Math.max(150, Math.round(((b.minutes_per_week || 300) * 1.1) / 10) * 10);
      const baseCnt = Math.max(3, Math.round(b.workouts_per_week || 5));
      const baseSlp = b.avg_sleep_hours ? Math.min(9.0, Math.max(7.2, Number((b.avg_sleep_hours + 0.2).toFixed(2)))) : 7.75;
      setVals(baseMin, baseCnt, 3, 8500, baseSlp, "00:00");
    }}
    this._setMsg("fit-goals-msg", "PRESET LOADED · CLICK SAVE", "warn");
  }}

  _bindEvents() {{
    document.getElementById("fit-open-entry-btn")?.addEventListener("click", () => this.openEntryModal("workout", true));
    document.getElementById("fit-open-weight-btn")?.addEventListener("click", () => this.openEntryModal("metric", true));
    document.getElementById("fit-open-goals-btn")?.addEventListener("click", () => this.openGoalsModal());
    document.getElementById("fit-min-goal-btn")?.addEventListener("click", () => this.openGoalsModal());

    document.getElementById("fit-mode-seg")?.addEventListener("click", e => {{
      const btn = e.target.closest("[data-fit-mode]");
      if (btn) this._setMode(btn.dataset.fitMode);
    }});

    document.getElementById("fit-cancel-edit-btn")?.addEventListener("click", () => this.closeEntryModal());
    this.entryBackdrop?.addEventListener("click", e => {{
      if (e.target === this.entryBackdrop) this.closeEntryModal();
    }});

    document.getElementById("fit-goals-close-btn")?.addEventListener("click", () => this.goalsBackdrop?.classList.remove("open"));
    this.goalsBackdrop?.addEventListener("click", e => {{
      if (e.target === this.goalsBackdrop) this.goalsBackdrop.classList.remove("open");
    }});
    document.querySelectorAll("[data-goal-preset]").forEach(btn => {{
      btn.addEventListener("click", () => this._applyGoalPreset(btn.dataset.goalPreset));
    }});

    document.getElementById("fit-log-form")?.addEventListener("submit", async e => {{
      e.preventDefault();
      const payload = this._collectEntryPayload();
      const isEdit = payload.id != null;
      const endpoint = isEdit ? "/console/fit/update" : "/console/fit";
      try {{
        const resp = await fetch(endpoint, {{
          method: "POST",
          headers: {{"Content-Type": "application/json"}},
          body: JSON.stringify(payload),
        }});
        const data = await resp.json();
        if (!resp.ok || !data.ok) throw new Error(data.error || "Save failed");
        this._resetForm();
        this.closeEntryModal();
        this.onStateUpdate(data.state);
      }} catch (err) {{
        this._setMsg("fit-form-msg", err.message, "dn");
      }}
    }});

    document.getElementById("fit-goals-form")?.addEventListener("submit", async e => {{
      e.preventDefault();
      const targetWtVal = document.getElementById("goal-wt").value;
      const payload = {{
        weekly_minutes_goal: Number(document.getElementById("goal-wk-min").value),
        weekly_workouts_goal: Number(document.getElementById("goal-wk-cnt").value),
        weekly_strength_goal: Number(document.getElementById("goal-wk-str").value),
        daily_steps_goal: Number(document.getElementById("goal-steps").value),
        daily_sleep_goal: Number(document.getElementById("goal-sleep").value),
        target_bedtime: document.getElementById("goal-bedtime").value || "00:00",
        target_weight_lbs: targetWtVal === "" ? null : Number(targetWtVal),
      }};
      const goalBtn = e.target.querySelector("button[type='submit']");
      const goalOrig = goalBtn ? goalBtn.textContent : "";
      if (goalBtn) {{ goalBtn.disabled = true; goalBtn.textContent = "Saving..."; }}
      try {{
        const resp = await fetch("/console/fit/goals", {{
          method: "POST",
          headers: {{"Content-Type": "application/json"}},
          body: JSON.stringify(payload),
        }});
        const data = await resp.json();
        if (!resp.ok || !data.ok) throw new Error(data.error || "Save failed");
        this._setMsg("fit-goals-msg", "TARGETS SAVED", "up");
        this.goalsBackdrop?.classList.remove("open");
        this.onStateUpdate(data.state);
      }} catch (err) {{
        this._setMsg("fit-goals-msg", err.message, "dn");
      }} finally {{
        if (goalBtn) {{ goalBtn.disabled = false; goalBtn.textContent = goalOrig; }}
      }}
    }});

    document.getElementById("fit-date-presets")?.addEventListener("click", e => {{
      const btn = e.target.closest("[data-range]");
      if (!btn) return;
      this.dateRange = btn.dataset.range;
      this.pinnedCycleDate = "";
      this.pinnedWeekStart = "";
      this._renderAllViews();
    }});

    ["fit-from", "fit-to"].forEach(id => {{
      document.getElementById(id)?.addEventListener("change", () => {{
        this.dateRange = "custom";
        this.dateFrom = document.getElementById("fit-from")?.value || "";
        this.dateTo = document.getElementById("fit-to")?.value || "";
        this.pinnedCycleDate = "";
        this.pinnedWeekStart = "";
        this._renderAllViews();
      }});
    }});

    document.getElementById("fit-quick-chips")?.addEventListener("click", e => {{
      const btn = e.target.closest("[data-qchip]");
      if (!btn) return;
      const chip = btn.dataset.qchip;
      this.quickChip = this.quickChip === chip ? "" : chip;
      this._renderActiveTags();
      this._renderHistory();
    }});

    document.getElementById("fit-reset-all-btn")?.addEventListener("click", () => this.resetFilters());
    document.getElementById("fit-active-bar")?.addEventListener("click", e => {{
      const clr = e.target.closest("[data-clear-tag]");
      if (!clr) return;
      const which = clr.dataset.clearTag;
      if (which === "ask") {{
        const ids = (this._currentVisibleRows || []).slice(0, 120).map(r => r.id);
        this.oracle.lockIds(ids, "", true);
        return;
      }}
      if (which === "all") return this.resetFilters();
      if (which === "cat") {{
        this.actCatFilter = "all";
        const sel = document.getElementById("fit-filter-cat");
        if (sel) sel.value = "all";
      }} else if (which === "act") {{
        this.actFilter = "";
      }} else if (which === "week") {{
        this.pinnedWeekStart = "";
      }} else if (which === "day") {{
        this.pinnedCycleDate = "";
        this.pinnedWeightDate = "";
      }} else if (which === "qchip") {{
        this.quickChip = "";
      }} else if (which === "search") {{
        const s = document.getElementById("fit-search");
        if (s) s.value = "";
      }}
      this._renderAllViews();
    }});

    document.getElementById("fit-rec-metric-seg")?.addEventListener("click", e => {{
      const btn = e.target.closest("[data-rec-metric]");
      if (!btn) return;
      this.recMetric = btn.dataset.recMetric;
      this._renderAllViews();
    }});
    document.getElementById("fit-rec-strain-btn")?.addEventListener("click", () => {{
      this.recShowStrain = !this.recShowStrain;
      this._renderAllViews();
    }});

    document.getElementById("fit-wt-scope-seg")?.addEventListener("click", e => {{
      const btn = e.target.closest("[data-wt-scope]");
      if (!btn) return;
      this.wtScope = btn.dataset.wtScope;
      this._renderAllViews();
    }});
    document.getElementById("fit-wt-roll-btn")?.addEventListener("click", () => {{
      this.wtShowRolling = !this.wtShowRolling;
      this._renderAllViews();
    }});
    document.getElementById("t5-weight-readout")?.addEventListener("click", e => {{
      const editBtn = e.target.closest("[data-wt-edit-id]");
      if (editBtn) {{
        const logs = (this.getState() || {{}}).fit_logs || [];
        const entry = logs.find(x => x.id === Number(editBtn.dataset.wtEditId));
        if (entry) this._startEdit(entry);
        return;
      }}
      const unpinBtn = e.target.closest("[data-wt-unpin]");
      if (unpinBtn) {{
        this.pinnedWeightDate = "";
        this._renderAllViews();
      }}
    }});

    document.getElementById("fit-wk-span-seg")?.addEventListener("click", e => {{
      const btn = e.target.closest("[data-wk-span]");
      if (!btn) return;
      this.wkSpan = Number(btn.dataset.wkSpan) || 8;
      this._renderAllViews();
    }});
    document.getElementById("fit-wk-metric-seg")?.addEventListener("click", e => {{
      const btn = e.target.closest("[data-wk-metric]");
      if (!btn) return;
      this.wkMetric = btn.dataset.wkMetric;
      this._renderAllViews();
    }});

    document.getElementById("fit-cat-sort-seg")?.addEventListener("click", e => {{
      const btn = e.target.closest("[data-cat-sort]");
      if (!btn) return;
      const key = btn.dataset.catSort;
      if (this.catSortKey === key) this.catSortDir = this.catSortDir === "desc" ? "asc" : "desc";
      else {{ this.catSortKey = key; this.catSortDir = key === "name" ? "asc" : "desc"; }}
      this._renderMixes(this.getState() || {{}});
    }});

    document.getElementById("fit-act-sort-seg")?.addEventListener("click", e => {{
      const btn = e.target.closest("[data-act-sort]");
      if (!btn) return;
      const key = btn.dataset.actSort;
      if (this.actSortKey === key) this.actSortDir = this.actSortDir === "desc" ? "asc" : "desc";
      else {{ this.actSortKey = key; this.actSortDir = key === "activity" ? "asc" : "desc"; }}
      this._renderMixes(this.getState() || {{}});
    }});
    document.getElementById("fit-act-search")?.addEventListener("input", e => {{
      this.actSearch = (e.target.value || "").trim().toLowerCase();
      this._renderMixes(this.getState() || {{}});
    }});

    document.getElementById("t5-category-mix")?.addEventListener("click", e => {{
      const row = e.target.closest("[data-mix-cat]");
      if (!row) return;
      const cat = row.dataset.mixCat;
      this.actCatFilter = this.actCatFilter === cat ? "all" : cat;
      const catSel = document.getElementById("fit-filter-cat");
      if (catSel) catSel.value = this.actCatFilter === "metrics" ? "metric" : this.actCatFilter;
      if (this.actCatFilter !== "all" && this.actFilter) {{
        this.actFilter = "";
      }}
      this._renderAllViews();
    }});

    document.getElementById("fit-act-mode-seg")?.addEventListener("click", e => {{
      const btn = e.target.closest("[data-act-mode]");
      if (!btn) return;
      this.actViewMode = btn.dataset.actMode;
      this._renderMixes(this.getState() || {{}});
    }});

    document.getElementById("fit-act-pills")?.addEventListener("click", e => {{
      const pill = e.target.closest("[data-act-cat]");
      if (!pill) return;
      this.actCatFilter = pill.dataset.actCat;
      const catSel = document.getElementById("fit-filter-cat");
      if (catSel) catSel.value = this.actCatFilter === "metrics" ? "metric" : this.actCatFilter;
      this._renderAllViews();
    }});

    document.getElementById("t5-logs")?.addEventListener("click", async e => {{
      const lockBtn = e.target.closest("[data-fit-lock]");
      if (lockBtn) {{
        const visIds = (this._currentVisibleRows || []).slice(0, this.showAllRows ? 5000 : 150).map(r => r.id);
        this.oracle.toggleRow(lockBtn.dataset.fitLock, e.shiftKey, visIds);
        return;
      }}
      const editBtn = e.target.closest("[data-fit-edit]");
      if (editBtn) {{
        const logs = (this.getState() || {{}}).fit_logs || [];
        const entry = logs.find(x => x.id === Number(editBtn.dataset.fitEdit));
        this._startEdit(entry);
        return;
      }}
      const delBtn = e.target.closest("[data-fit-del]");
      if (!delBtn) return;
      try {{
        const resp = await fetch("/console/fit/delete", {{
          method: "POST",
          headers: {{"Content-Type": "application/json"}},
          body: JSON.stringify({{id: Number(delBtn.dataset.fitDel)}}),
        }});
        const data = await resp.json();
        if (!resp.ok || !data.ok) throw new Error(data.error || "Delete failed");
        this.onStateUpdate(data.state);
      }} catch (err) {{
        this._setMsg("fit-form-msg", err.message, "dn");
      }}
    }});

    document.getElementById("fit-search")?.addEventListener("input", () => {{
      this._renderActiveTags();
      this._renderHistory();
    }});
    document.getElementById("fit-filter-cat")?.addEventListener("change", e => {{
      const val = e.target.value || "all";
      if (!["workout", "metric"].includes(val)) this.actCatFilter = val;
      this._renderAllViews();
    }});
    document.getElementById("fit-filter-days")?.addEventListener("change", e => {{
      const v = String(e.target.value || "0");
      this.dateRange = v === "0" ? "all" : v;
      this.pinnedCycleDate = "";
      this.pinnedWeekStart = "";
      this._renderAllViews();
    }});
    document.getElementById("fit-show-all-btn")?.addEventListener("click", () => {{
      this.showAllRows = !this.showAllRows;
      this._renderHistory();
    }});
    document.getElementById("fit-export-view-btn")?.addEventListener("click", () => this._exportCurrentViewCsv());

    document.getElementById("t5-activity-mix")?.addEventListener("click", e => {{
      const btn = e.target.closest("[data-toggle-unlabeled]");
      if (btn) {{
        this.showUnlabeledOther = !this.showUnlabeledOther;
        this._renderMixes(this.getState() || {{}});
        return;
      }}
      const row = e.target.closest("[data-act-name]");
      if (row) {{
        const act = row.dataset.actName;
        this.actFilter = this.actFilter === act ? "" : act;
        this._renderAllViews();
      }}
    }});

    SvgChartRenderer.bindInteractive(document.getElementById("t5-recovery-svg"), {{
      onInspect: d => this._showRecoveryReadout(d, false),
      onSelect: d => {{
        this.pinnedCycleDate = this.pinnedCycleDate === d.date ? "" : d.date;
        this._renderAllViews();
      }},
      onLeave: () => {{
        if (!this.pinnedCycleDate) this._showRecoveryReadout(null, false);
      }},
    }});

    SvgChartRenderer.bindInteractive(document.getElementById("t5-weight-svg"), {{
      onInspect: d => this._showWeightReadout(d, false),
      onSelect: d => {{
        this.pinnedWeightDate = this.pinnedWeightDate === d.date ? "" : d.date;
        this._renderAllViews();
      }},
      onLeave: () => {{
        if (!this.pinnedWeightDate) this._showWeightReadout(null, false);
      }},
    }});

    SvgChartRenderer.bindInteractive(document.getElementById("t5-minutes-svg"), {{
      onInspect: d => this._showMinutesReadout(d, false),
      onSelect: d => {{
        this.pinnedWeekStart = this.pinnedWeekStart === d.week_start ? "" : d.week_start;
        this._renderAllViews();
      }},
      onLeave: () => {{
        if (!this.pinnedWeekStart) this._showMinutesReadout(null, false);
      }},
    }});

    document.getElementById("fit-import-open-btn")?.addEventListener("click", () => {{
      if (!this.importBackdrop) return;
      this.pendingZipBase64 = "";
      this._setMsg("fit-import-msg", "Supports WHOOP export .zip/.csv, generic CSV, JSON, or Apple Health XML.");
      this.importBackdrop.classList.add("open");
    }});
    document.getElementById("fit-import-cancel-btn")?.addEventListener("click", () => {{
      this.pendingZipBase64 = "";
      this.importBackdrop?.classList.remove("open");
    }});
    this.importBackdrop?.addEventListener("click", e => {{
      if (e.target === this.importBackdrop) {{
        this.pendingZipBase64 = "";
        this.importBackdrop.classList.remove("open");
      }}
    }});
    document.getElementById("fit-import-text")?.addEventListener("input", () => {{
      this.pendingZipBase64 = "";
    }});
    document.getElementById("fit-import-file")?.addEventListener("change", async e => {{
      const file = e.target.files && e.target.files[0];
      if (!file) return;
      const name = file.name.toLowerCase();
      const fmtEl = document.getElementById("fit-import-format");
      if (name.endsWith(".zip")) {{
        const buf = new Uint8Array(await file.arrayBuffer());
        let bin = "";
        for (let i = 0; i < buf.length; i += 8192) {{
          bin += String.fromCharCode(...buf.subarray(i, i + 8192));
        }}
        this.pendingZipBase64 = btoa(bin);
        fmtEl.value = "whoop_zip";
        document.getElementById("fit-import-text").value = `[WHOOP ZIP ready: ${{file.name}} (${{Math.round(file.size / 1024)}} KB)]`;
        this._setMsg("fit-import-msg", "ZIP loaded. Click IMPORT ENTRIES to merge.", "warn");
        return;
      }}
      this.pendingZipBase64 = "";
      const text = await file.text();
      document.getElementById("fit-import-text").value = text;
      if (name.endsWith(".json")) fmtEl.value = "json";
      else if (name.endsWith(".xml")) fmtEl.value = "apple_health";
      else if (name.endsWith(".csv")) fmtEl.value = "auto";
    }});
    document.getElementById("fit-import-form")?.addEventListener("submit", async e => {{
      e.preventDefault();
      const fmt = document.getElementById("fit-import-format").value;
      const content = this.pendingZipBase64 || document.getElementById("fit-import-text").value;
      try {{
        const resp = await fetch("/console/fit/import", {{
          method: "POST",
          headers: {{"Content-Type": "application/json"}},
          body: JSON.stringify({{format: this.pendingZipBase64 ? "whoop_zip" : fmt, content}}),
        }});
        const data = await resp.json();
        if (!resp.ok || !data.ok) throw new Error(data.error || "Import failed");
        this.pendingZipBase64 = "";
        this._setMsg("fit-import-msg", `Imported ${{data.imported}} entries (${{data.skipped}} skipped).`, "up");
        this.onStateUpdate(data.state);
      }} catch (err) {{
        this._setMsg("fit-import-msg", err.message, "dn");
      }}
    }});
  }}

  resetFilters() {{
    this.dateRange = "30";
    this.dateFrom = "";
    this.dateTo = "";
    this.quickChip = "";
    this.pinnedCycleDate = "";
    this.pinnedWeightDate = "";
    this.pinnedWeekStart = "";
    this.actCatFilter = "all";
    this.actFilter = "";
    this.actSearch = "";
    this.tableSortKey = "log_date";
    this.tableSortDir = "desc";
    const sEl = document.getElementById("fit-search");
    if (sEl) sEl.value = "";
    const actSEl = document.getElementById("fit-act-search");
    if (actSEl) actSEl.value = "";
    const catSel = document.getElementById("fit-filter-cat");
    if (catSel) catSel.value = "all";
    this._renderAllViews();
  }}

  _resolveBounds(asOfDate) {{
    const end = asOfDate || ((this.getState() || {{}}).fit_summary || {{}}).as_of_date || this._todayStr();
    if (this.dateRange === "all") return {{from: "", to: "", label: "ALL TIME"}};
    if (this.dateRange === "ytd") return {{from: end.slice(0, 4) + "-01-01", to: end, label: "YTD"}};
    if (this.dateRange === "custom") {{
      const f = this.dateFrom || "", t = this.dateTo || "";
      const lbl = (f || t) ? `${{f || "..."}}..${{t || "..."}}` : "CUSTOM";
      return {{from: f, to: t, label: lbl}};
    }}
    const days = Number(this.dateRange || 30);
    return {{from: FitClientAnalytics.shiftDate(end, -(days - 1)), to: end, label: `${{days}}D`}};
  }}

  _syncScopeControls(bounds) {{
    document.querySelectorAll("[data-range]").forEach(b => b.classList.toggle("active", b.dataset.range === this.dateRange));
    document.querySelectorAll("[data-qchip]").forEach(b => b.classList.toggle("active", b.dataset.qchip === this.quickChip));
    document.querySelectorAll("[data-rec-metric]").forEach(b => b.classList.toggle("active", b.dataset.recMetric === this.recMetric));
    document.getElementById("fit-rec-strain-btn")?.classList.toggle("active", this.recShowStrain);
    document.querySelectorAll("[data-wt-scope]").forEach(b => b.classList.toggle("active", b.dataset.wtScope === this.wtScope));
    document.getElementById("fit-wt-roll-btn")?.classList.toggle("active", this.wtShowRolling);
    document.querySelectorAll("[data-wk-span]").forEach(b => b.classList.toggle("active", Number(b.dataset.wkSpan) === this.wkSpan));
    document.querySelectorAll("[data-wk-metric]").forEach(b => b.classList.toggle("active", b.dataset.wkMetric === this.wkMetric));
    const fromEl = document.getElementById("fit-from");
    const toEl = document.getElementById("fit-to");
    if (fromEl && document.activeElement !== fromEl) fromEl.value = bounds.from;
    if (toEl && document.activeElement !== toEl) toEl.value = bounds.to;
    const daysSel = document.getElementById("fit-filter-days");
    if (daysSel) {{
      const matched = ["7", "30", "90"].includes(this.dateRange) ? this.dateRange : "0";
      daysSel.value = matched;
    }}
  }}

  _renderActiveTags() {{
    const bar = document.getElementById("fit-active-bar");
    if (!bar) return;
    const tags = [];
    if (this.actCatFilter !== "all") tags.push(["cat", `CAT: ${{this.actCatFilter.toUpperCase()}}`]);
    if (this.actFilter) tags.push(["act", `ACT: ${{this.actFilter}}`]);
    if (this.pinnedWeekStart) tags.push(["week", `WK: ${{this.pinnedWeekStart}}..${{FitClientAnalytics.shiftDate(this.pinnedWeekStart, 6)}}`]);
    if (this.pinnedCycleDate || this.pinnedWeightDate) {{
      const d = this.pinnedCycleDate || this.pinnedWeightDate;
      tags.push(["day", `DAY: ${{d}}`]);
    }}
    if (this.quickChip) tags.push(["qchip", `FILTER: ${{this.quickChip.replace("has_", "").toUpperCase()}}`]);
    const q = (document.getElementById("fit-search")?.value || "").trim();
    if (q) tags.push(["search", `SEARCH: "${{q}}"`]);
    if (!tags.length) {{
      bar.classList.remove("open");
      bar.innerHTML = "";
      return;
    }}
    bar.classList.add("open");
    bar.innerHTML = `<span class="caps">Active Cross-Filters:</span>` +
      tags.map(([k, txt]) => `<button type="button" class="fit-tag-btn" data-clear-tag="${{Formatters.esc(k)}}">${{Formatters.esc(txt)}} &times;</button>`).join("") +
      `<button type="button" class="fit-tag-btn" data-clear-tag="ask" style="border-color:var(--green);color:var(--green);margin-left:auto">&#9672; ASK AI ABOUT THIS VIEW</button>` +
      `<button type="button" class="tile-mini-btn" data-clear-tag="all">CLEAR ALL</button>`;
  }}

  _showRecoveryReadout(d, isPinned) {{
    const el = document.getElementById("t5-recovery-readout");
    if (!el) return;
    if (!d) {{
      el.classList.remove("pinned");
      el.textContent = "Hover or tap any day to inspect biometrics & isolate date in log";
      return;
    }}
    el.classList.toggle("pinned", Boolean(isPinned));
    const parts = [
      `<b>${{Formatters.esc(d.date)}}</b>`,
      d.recovery_pct != null ? `Rec <span class="${{FitFormat.recoveryClass(d.recovery_pct)}}">${{d.recovery_pct}}%</span>` : null,
      d.hrv_ms != null ? `HRV ${{d.hrv_ms}}ms` : null,
      d.rhr_bpm != null ? `RHR ${{d.rhr_bpm}}bpm` : null,
      d.sleep_hours != null ? `Sleep ${{d.sleep_hours}}h` : null,
      d.strain != null ? `Strain ${{d.strain}}` : null,
      d.sleep_onset ? `Bed ${{d.sleep_onset}}${{d.wake_onset ? "→" + d.wake_onset : ""}}` : null,
    ].filter(Boolean);
    el.innerHTML = `<span>${{parts.join(" · ")}}</span>` +
      `<span class="caps">${{isPinned ? "PINNED IN LOG · TAP BAR AGAIN TO CLEAR" : "TAP BAR TO FILTER LOG"}}</span>`;
  }}

  _showWeightReadout(d, isPinned) {{
    const el = document.getElementById("t5-weight-readout");
    if (!el) return;
    if (!d) {{
      el.classList.remove("pinned");
      el.textContent = "Hover or tap any weigh-in dot to view date, note & quick-edit";
      return;
    }}
    el.classList.toggle("pinned", Boolean(isPinned));
    const noteTxt = d.notes ? ` · "${{Formatters.esc(d.notes)}}"` : "";
    const actions = isPinned
      ? `<span style="display:flex;gap:6px">${{d.id ? `<button type="button" class="tile-mini-btn" data-wt-edit-id="${{d.id}}">EDIT ENTRY</button>` : ""}}<button type="button" class="tile-mini-btn" data-wt-unpin="1">UNPIN</button></span>`
      : `<span class="caps">TAP DOT TO PIN / EDIT</span>`;
    el.innerHTML = `<span><b>${{Formatters.esc(d.date)}}</b> · ${{d.weight_lbs}} lb (7d avg ${{d.rolling_lbs}} lb)${{noteTxt}}</span>${{actions}}`;
  }}

  _showMinutesReadout(wk, isPinned) {{
    const el = document.getElementById("t5-minutes-readout");
    if (!el) return;
    if (!wk) {{
      el.classList.remove("pinned");
      el.textContent = "Hover or tap any week bar to inspect volume & filter that week";
      return;
    }}
    el.classList.toggle("pinned", Boolean(isPinned));
    el.innerHTML = `<span><b>Wk ${{Formatters.esc(wk.week_start)}}..${{Formatters.esc(wk.week_end || "")}}</b> · ${{FitFormat.hm(wk.minutes || 0)}} · ${{wk.workouts || 0}} sessions</span>` +
      `<span class="caps">${{isPinned ? "WEEK FILTERED IN LOG · TAP AGAIN TO CLEAR" : "TAP BAR TO ISOLATE WEEK"}}</span>`;
  }}

  _renderAllViews() {{
    const st = this.getState() || {{}};
    const fs = st.fit_summary || {{}};
    const bounds = this._resolveBounds(fs.as_of_date);
    this._syncScopeControls(bounds);
    this._renderActiveTags();
    this._renderMixes(st, bounds);
    this.redrawCharts(bounds);
    this._renderHistory(bounds);
  }}

  _syncGoalsInputs(goals, force = false) {{
    const form = document.getElementById("fit-goals-form");
    const active = document.activeElement;
    if (!force && form && active && form.contains(active) && ["INPUT", "SELECT", "TEXTAREA"].includes(active.tagName)) return;
    document.getElementById("goal-wk-min").value = goals.weekly_minutes_goal ?? 150;
    document.getElementById("goal-wk-cnt").value = goals.weekly_workouts_goal ?? 4;
    document.getElementById("goal-wk-str").value = goals.weekly_strength_goal ?? 3;
    document.getElementById("goal-steps").value = goals.daily_steps_goal ?? 8000;
    document.getElementById("goal-sleep").value = goals.daily_sleep_goal ?? 7.5;
    document.getElementById("goal-bedtime").value = goals.target_bedtime || "00:00";
    document.getElementById("goal-wt").value = goals.target_weight_lbs != null ? goals.target_weight_lbs : "";
  }}

  _renderMixes(st, boundsOpt = null) {{
    const fs = st.fit_summary || {{}};
    const logs = st.fit_logs || [];
    const bounds = boundsOpt || this._resolveBounds(fs.as_of_date);
    const hasCustomRange = this.dateRange !== "30";
    const computed = (logs.length || hasCustomRange)
      ? FitClientAnalytics.computeMixes(logs, bounds.from, bounds.to, this.showUnlabeledOther)
      : {{
          totalMinutes: fs.d30_minutes ?? 0,
          totalSessions: fs.d30_workouts ?? 0,
          categories: [...(fs.category_breakdown || [])],
          activities: [...(fs.activity_breakdown || [])],
          unlabeledOther: fs.unlabeled_other || {{sessions: 0, minutes: 0, pct: 0}},
        }};
    const unlabeled = computed.unlabeledOther || {{sessions: 0, minutes: 0, pct: 0}};

    const dirMultCat = this.catSortDir === "asc" ? 1 : -1;
    const mix = [...computed.categories].sort((a, b) => {{
      if (this.catSortKey === "name") return dirMultCat * a.category.localeCompare(b.category);
      if (this.catSortKey === "sessions") return dirMultCat * ((a.sessions - b.sessions) || (a.minutes - b.minutes));
      return dirMultCat * ((a.minutes - b.minutes) || (a.sessions - b.sessions));
    }});
    document.querySelectorAll("[data-cat-sort]").forEach(b => b.classList.toggle("active", b.dataset.catSort === this.catSortKey));

    document.getElementById("fit-cat-title").textContent = `Category Mix (${{bounds.label}})`;
    document.getElementById("fit-act-title").textContent = `Activity Breakdown (${{bounds.label}})`;
    document.getElementById("fit-mix-meta").textContent = `${{FitFormat.hm(computed.totalMinutes)}} · ${{computed.totalSessions}}X`;

    document.getElementById("t5-category-mix").innerHTML = mix.length
      ? mix.map(m => {{
          const isActive = this.actCatFilter === m.category;
          const cnt = m.sessions != null ? `${{m.sessions}}x · ` : "";
          return `<div class="fit-meter-row ${{isActive ? "active" : ""}}" data-mix-cat="${{Formatters.esc(m.category)}}">` +
            `<span>${{Formatters.esc(m.category.toUpperCase())}}</span>` +
            `<div class="fit-prog-track" style="margin:0"><div class="fit-prog-fill ${{isActive ? "up" : ""}}" style="width:${{Math.min(100, m.pct)}}%"></div></div>` +
            `<span style="text-align:right">${{cnt}}${{FitFormat.hm(m.minutes)}} · ${{Math.round(m.pct)}}%</span></div>`;
        }}).join("")
      : `<div style="color:var(--dim);font-size:11px">No workouts in ${{Formatters.esc(bounds.label)}}.</div>`;

    const cats = ["all", ...computed.categories.map(m => m.category)];
    const pillsEl = document.getElementById("fit-act-pills");
    if (pillsEl) {{
      pillsEl.innerHTML = cats.map(c =>
        `<button type="button" class="fit-pill ${{this.actCatFilter === c ? "active" : ""}}" data-act-cat="${{Formatters.esc(c)}}">${{Formatters.esc(c === "all" ? "ALL" : c.toUpperCase())}}</button>`
      ).join("");
    }}

    document.querySelectorAll("[data-act-mode]").forEach(b => b.classList.toggle("active", b.dataset.actMode === this.actViewMode));
    const actLabels = {{minutes: "TIME", sessions: "CNT", pct: "%", activity: "NAME"}};
    document.querySelectorAll("[data-act-sort]").forEach(b => {{
      const k = b.dataset.actSort;
      const isAct = k === this.actSortKey;
      b.classList.toggle("active", isAct);
      b.innerHTML = actLabels[k] + (isAct ? (this.actSortDir === "asc" ? "&#9652;" : "&#9662;") : "");
    }});

    let filteredActs = computed.activities.filter(a => {{
      if (this.actCatFilter !== "all" && a.category !== this.actCatFilter) return false;
      if (this.actSearch && !a.activity.toLowerCase().includes(this.actSearch) && !a.category.toLowerCase().includes(this.actSearch)) return false;
      return true;
    }});
    const dirMultAct = this.actSortDir === "asc" ? 1 : -1;
    filteredActs.sort((a, b) => {{
      if (this.actSortKey === "activity") return dirMultAct * a.activity.localeCompare(b.activity);
      if (this.actSortKey === "sessions") return dirMultAct * ((a.sessions - b.sessions) || (a.minutes - b.minutes));
      if (this.actSortKey === "pct") return dirMultAct * ((a.pct - b.pct) || (a.minutes - b.minutes));
      return dirMultAct * ((a.minutes - b.minutes) || (a.sessions - b.sessions));
    }});

    const maxActPct = filteredActs.length ? Math.max(1, ...filteredActs.map(a => a.pct || 0)) : 100;
    const renderActRow = (a, showCat) => {{
      const barPct = Math.min(100, ((a.pct || 0) / maxActPct) * 100);
      const catTag = showCat ? `<small>${{Formatters.esc(a.category)}}</small>` : "";
      const keyAct = a.rawActivity || a.activity;
      const isPin = this.actFilter === keyAct;
      return `<div class="fit-act-row ${{isPin ? "active" : ""}}" data-act-name="${{Formatters.esc(keyAct)}}">` +
        `<span class="fit-act-name" title="${{Formatters.esc(a.activity)}}">${{Formatters.esc(a.activity)}}${{catTag}}</span>` +
        `<span style="color:var(--dim);text-align:right">${{a.sessions}}x</span>` +
        `<div class="fit-prog-track" style="margin:0"><div class="fit-prog-fill ${{isPin || this.actCatFilter !== "all" ? "up" : ""}}" style="width:${{barPct.toFixed(1)}}%"></div></div>` +
        `<span style="text-align:right">${{FitFormat.hm(a.minutes)}} · ${{Number(a.pct || 0).toFixed(1)}}%</span></div>`;
    }};

    const footerHtml = unlabeled.sessions > 0
      ? `<div class="fit-act-foot"><span>${{this.showUnlabeledOther ? "Showing" : "Hiding"}} ${{unlabeled.sessions}} generic WHOOP "Activity" in Other (${{FitFormat.hm(unlabeled.minutes)}} · ${{unlabeled.pct}}%)</span><button type="button" class="tile-mini-btn" data-toggle-unlabeled="1">${{this.showUnlabeledOther ? "HIDE" : "SHOW"}}</button></div>`
      : "";

    const actEl = document.getElementById("t5-activity-mix");
    if (!actEl) return;
    if (!filteredActs.length) {{
      actEl.innerHTML = `<div style="padding:10px;color:var(--dim);font-size:11px">No named activities match this filter.</div>` + footerHtml;
      return;
    }}
    if (this.actViewMode === "grouped") {{
      const orderCats = this.actCatFilter === "all" ? mix : mix.filter(m => m.category === this.actCatFilter);
      actEl.innerHTML = orderCats.map(catObj => {{
        const list = filteredActs.filter(a => a.category === catObj.category);
        if (!list.length) return "";
        const hdr = `<div class="fit-cat-hdr"><span>${{Formatters.esc(catObj.category.toUpperCase())}} (${{catObj.sessions || list.length}}x)</span><span>${{FitFormat.hm(catObj.minutes)}} · ${{Math.round(catObj.pct)}}%</span></div>`;
        return hdr + list.map(a => renderActRow(a, false)).join("");
      }}).join("") + footerHtml;
    }} else {{
      actEl.innerHTML = filteredActs.map(a => renderActRow(a, true)).join("") + footerHtml;
    }}
  }}

  redrawCharts(boundsOpt = null) {{
    const st = this.getState() || {{}};
    const fs = st.fit_summary || {{}};
    const fg = st.fit_goals || {{}};
    const logs = st.fit_logs || [];
    const bounds = boundsOpt || this._resolveBounds(fs.as_of_date);

    // 1. Recovery / Biometrics Chart
    const recSeries = FitClientAnalytics.buildRecoverySeries(logs, fs.recovery_series, bounds.from, bounds.to);
    const recNames = {{recovery: "Recovery %", hrv: "HRV (ms)", rhr: "Resting HR (bpm)", sleep: "Sleep Duration (h)"}};
    document.getElementById("t5-rec-title").textContent = `WHOOP ${{recNames[this.recMetric] || "Recovery"}}${{this.recShowStrain ? " & Day Strain" : ""}}`;
    document.getElementById("t5-recovery-meta").textContent = recSeries.length
      ? `${{recSeries.length}} CYCLES (${{bounds.label}})${{this.recShowStrain ? " · WHITE = STRAIN" : ""}}`
      : `0 CYCLES (${{bounds.label}})`;
    SvgChartRenderer.renderRecoveryTrend(document.getElementById("t5-recovery-svg"), recSeries, 800, 190, {{
      metric: this.recMetric,
      showStrain: this.recShowStrain,
      pinnedDate: this.pinnedCycleDate,
    }});
    if (this.pinnedCycleDate) {{
      const pRec = recSeries.find(x => x.date === this.pinnedCycleDate);
      this._showRecoveryReadout(pRec || null, Boolean(pRec));
    }} else {{
      this._showRecoveryReadout(null, false);
    }}

    // 2. Weight Trend Chart
    const wtSeries = FitClientAnalytics.buildWeightSeries(logs, fs.weight_series, bounds.from, bounds.to, this.wtScope === "scope");
    const bfTxt = fs.latest_body_fat_pct != null ? ` · BF ${{fs.latest_body_fat_pct}}%` : "";
    const wtDateSpan = wtSeries.length > 1 ? ` · ${{wtSeries[0].date.slice(2)}} to ${{wtSeries[wtSeries.length - 1].date.slice(2)}}` : "";
    const wtMetaEl = document.getElementById("t5-weight-meta");
    if (wtMetaEl) wtMetaEl.textContent = wtSeries.length ? `${{wtSeries.length}} WEIGH-INS${{wtDateSpan}}${{bfTxt}}` : "0 IN WINDOW";
    SvgChartRenderer.renderWeightTrend(document.getElementById("t5-weight-svg"), wtSeries, fg.target_weight_lbs, 700, 158, {{
      showRolling: this.wtShowRolling,
      pinnedDate: this.pinnedWeightDate,
    }});
    if (this.pinnedWeightDate) {{
      const pWt = wtSeries.find(x => x.date === this.pinnedWeightDate);
      this._showWeightReadout(pWt || null, Boolean(pWt));
    }} else {{
      this._showWeightReadout(null, false);
    }}

    // 3. Weekly Volume Chart
    const wkCat = !["all", "workout", "metric"].includes(this.actCatFilter) ? this.actCatFilter : "all";
    const wkSeries = logs.length
      ? FitClientAnalytics.buildWeeklySeries(logs, fg, bounds.to || fs.as_of_date, this.wkSpan, wkCat, this.actFilter)
      : (fs.weekly_minutes_series || []);
    let wkGoalVal = this.wkMetric === "workouts" ? (fg.weekly_workouts_goal || 5) : (fg.weekly_minutes_goal || 150);
    if (this.wkMetric === "workouts" && wkCat === "strength" && fg.weekly_strength_goal) wkGoalVal = fg.weekly_strength_goal;
    const scopeTxt = this.actFilter ? ` · ${{this.actFilter}}` : (wkCat !== "all" ? ` · ${{wkCat.toUpperCase()}}` : "");
    document.getElementById("t5-min-title").textContent = `Weekly ${{this.wkMetric === "workouts" ? "Sessions" : "Active Minutes"}} (${{this.wkSpan}}W${{scopeTxt}})`;
    document.getElementById("t5-minutes-meta").textContent = `GOAL: ${{wkGoalVal}} ${{this.wkMetric === "workouts" ? "X/WK" : "MIN/WK"}}`;
    SvgChartRenderer.renderWeeklyMinutesBars(document.getElementById("t5-minutes-svg"), wkSeries, wkGoalVal, 700, 158, {{
      metric: this.wkMetric,
      pinnedWeek: this.pinnedWeekStart,
    }});
    if (this.pinnedWeekStart) {{
      const pWk = wkSeries.find(x => x.week_start === this.pinnedWeekStart);
      this._showMinutesReadout(pWk || null, Boolean(pWk));
    }} else {{
      this._showMinutesReadout(null, false);
    }}
  }}

  _filterLogs(logs, boundsOpt = null) {{
    const q = (document.getElementById("fit-search")?.value || "").trim().toLowerCase();
    const cat = document.getElementById("fit-filter-cat")?.value || "all";
    const bounds = boundsOpt || this._resolveBounds();
    const wkEnd = this.pinnedWeekStart ? FitClientAnalytics.shiftDate(this.pinnedWeekStart, 6) : "";
    const pinDay = this.pinnedCycleDate || this.pinnedWeightDate;

    return logs.filter(l => {{
      const dt = (l.log_date || "").slice(0, 10);
      if (pinDay && dt !== pinDay) return false;
      if (!pinDay && this.pinnedWeekStart && (dt < this.pinnedWeekStart || dt > wkEnd)) return false;
      if (!pinDay && !this.pinnedWeekStart) {{
        if (bounds.from && dt < bounds.from) return false;
        if (bounds.to && dt > bounds.to) return false;
      }}
      if (cat === "workout" && l.entry_kind === "metric") return false;
      if (cat === "metric" && l.entry_kind === "workout") return false;
      if (!["all", "workout", "metric"].includes(cat) && l.category !== cat) return false;
      if (this.actFilter && (l.activity || "").trim() !== this.actFilter) return false;

      if (this.quickChip === "has_weight" && l.weight_lbs == null) return false;
      if (this.quickChip === "has_sleep" && l.sleep_hours == null) return false;
      if (this.quickChip === "whoop" && !((l.source === "whoop" && l.entry_kind === "metric"))) return false;
      if (this.quickChip === "strength" && l.category !== "strength") return false;
      if (this.quickChip === "workout" && !FitClientAnalytics.isWorkoutRow(l)) return false;

      if (q) {{
        const hay = `${{l.log_date}} ${{l.activity}} ${{l.category}} ${{l.notes}} ${{l.source}} ${{l.sleep_onset || ""}}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }}
      return true;
    }});
  }}

  _sortLogs(rows) {{
    const key = this.tableSortKey || "log_date";
    const mult = this.tableSortDir === "asc" ? 1 : -1;
    const valOf = row => {{
      if (key === "_detail_rank") {{
        return row.strain ?? row.load_lbs ?? row.distance_mi ?? row.hrv_ms ?? row.calories ?? null;
      }}
      if (key === "duration_min") return row.duration_min || null;
      return row[key] === "" ? null : row[key];
    }};
    return [...rows].sort((a, b) => {{
      const va = valOf(a), vb = valOf(b);
      if (va == null && vb == null) return (b.id || 0) - (a.id || 0);
      if (va == null) return 1;
      if (vb == null) return -1;
      if (typeof va === "number" && typeof vb === "number") return mult * (va - vb) || ((b.id || 0) - (a.id || 0));
      return mult * String(va).localeCompare(String(vb)) || ((b.id || 0) - (a.id || 0));
    }});
  }}

  _renderHistory(boundsOpt = null) {{
    const st = this.getState() || {{}};
    const logs = st.fit_logs || [];
    const fs = st.fit_summary || {{}};
    const bounds = boundsOpt || this._resolveBounds(fs.as_of_date);
    const filtered = this._sortLogs(this._filterLogs(logs, bounds));
    this._currentVisibleRows = filtered;
    const visible = this.showAllRows ? filtered : filtered.slice(0, 150);
    const metaEl = document.getElementById("t5-logs-meta");
    if (metaEl) metaEl.textContent = `${{visible.length}} / ${{filtered.length}} MATCHED (${{logs.length}} STORED)`;
    const showAllBtn = document.getElementById("fit-show-all-btn");
    if (showAllBtn) {{
      showAllBtn.style.display = filtered.length > 150 ? "inline-flex" : "none";
      showAllBtn.textContent = this.showAllRows ? "SHOW 150" : `SHOW ALL (${{filtered.length}})`;
    }}

    const cols = [
      {{key: "_lock", label: "Pick", sortable: false}},
      {{key: "log_date", label: "Date", sortable: true}},
      {{key: "category", label: "Type", sortable: true}},
      {{key: "activity", label: "Activity", sortable: true}},
      {{key: "duration_min", label: "Min", sortable: true}},
      {{key: "weight_lbs", label: "Wt (lb)", sortable: true}},
      {{key: "sleep_hours", label: "Sleep", sortable: true}},
      {{key: "recovery_pct", label: "Rec %", sortable: true}},
      {{key: "_detail_rank", label: "Details / Biometrics", sortable: true}},
      {{key: "notes", label: "Notes", sortable: true}},
      {{key: "_action", label: "Action", sortable: false}},
    ];
    TableRenderer.renderSortable(
      document.getElementById("t5-logs"),
      cols,
      visible.map(l => {{
        const kind = l.entry_kind || "workout";
        const kindLabel = kind === "metric" ? "METRIC" : (l.category || kind).toUpperCase();
        const isLocked = this.oracle?.lockedIds?.has(l.id);
        const det = [FitFormat.entryDetails(l), l.hrv_ms != null ? `${{l.hrv_ms}}ms` : null, l.rhr_bpm != null ? `${{l.rhr_bpm}}bpm` : null, l.sleep_onset ? `Bed ${{l.sleep_onset}}` : null]
          .filter(x => x && x !== "—").join(" · ") || "—";
        const recCls = FitFormat.recoveryClass(l.recovery_pct);
        const recCell = l.recovery_pct != null ? `<span class="${{recCls}}">${{l.recovery_pct}}%</span>` : "—";
        return {{
          rowClass: isLocked ? "fit-row-locked" : "",
          cells: [
            `<button class="fit-lock-btn ${{isLocked ? "active" : ""}}" type="button" data-fit-lock="${{l.id}}" title="Click (or Shift+Click range) to include in Ask AI">${{isLocked ? "&#9672;" : "+"}}</button>`,
            Formatters.esc(l.log_date),
            `<span class="fit-badge ${{Formatters.esc(kind)}}">${{Formatters.esc(kindLabel)}}</span>`,
            `<b>${{Formatters.esc(l.activity)}}</b>`,
            l.duration_min ? String(l.duration_min) : "—",
            l.weight_lbs != null ? String(l.weight_lbs) : "—",
            l.sleep_hours != null ? `${{l.sleep_hours}}h` : "—",
            recCell,
            Formatters.esc(det),
            `<span class="clip" title="${{Formatters.esc(l.notes || "")}}">${{Formatters.esc(l.notes || "—")}}</span>`,
            `<div style="display:flex;gap:4px"><button class="tile-mini-btn" type="button" data-fit-edit="${{l.id}}">EDIT</button><button class="tile-mini-btn" type="button" data-fit-del="${{l.id}}">DEL</button></div>`,
          ],
        }};
      }}),
      {{
        sortKey: this.tableSortKey,
        sortDir: this.tableSortDir,
        onSort: key => {{
          if (this.tableSortKey === key) this.tableSortDir = this.tableSortDir === "desc" ? "asc" : "desc";
          else {{
            this.tableSortKey = key;
            this.tableSortDir = (key === "activity" || key === "category" || key === "notes") ? "asc" : "desc";
          }}
          this._renderHistory();
        }},
        emptyMsg: "No entries match current date/chart/table filters. Click RESET ALL above.",
      }}
    );
    this.oracle?._syncLockMeta();
  }}

  _exportCurrentViewCsv() {{
    const rows = this._currentVisibleRows || [];
    const cols = ["log_date", "entry_kind", "category", "activity", "duration_min", "calories", "sets", "reps", "load_lbs", "distance_mi", "weight_lbs", "body_fat_pct", "sleep_hours", "sleep_onset", "wake_onset", "sleep_consistency_pct", "recovery_pct", "hrv_ms", "rhr_bpm", "strain", "notes", "source"];
    const escCsv = v => {{
      const s = v == null ? "" : String(v);
      return /[",\\n\\r]/.test(s) ? `"${{s.replace(/"/g, '""')}}"` : s;
    }};
    const csv = [cols.join(","), ...rows.map(r => cols.map(c => escCsv(r[c])).join(","))].join("\\r\\n");
    const blob = new Blob([csv], {{type: "text/csv;charset=utf-8"}});
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "ym-fit-filtered.csv";
    document.body.appendChild(a);
    a.click();
    a.remove();
  }}

  hydrate(consoleState) {{
    const st = consoleState || {{}};
    const fs = st.fit_summary || {{}};
    const fg = st.fit_goals || {{}};

    const wkCnt = fs.week_workouts ?? 0;
    const wkTarget = fg.weekly_workouts_goal || 4;
    const wkStr = fs.week_strength_workouts ?? 0;
    const wkStrTarget = fg.weekly_strength_goal || 3;
    const wkMin = fs.week_minutes ?? 0;
    const wkGoal = fg.weekly_minutes_goal || 150;
    const wkPct = fs.week_goal_pct ?? 0;
    const wt = fs.latest_weight_lbs;
    const d7 = FitFormat.deltaInfo(fs.weight_delta_7d, wt, fg.target_weight_lbs);
    const d30 = FitFormat.deltaInfo(fs.weight_delta_30d, wt, fg.target_weight_lbs);
    const streak = fs.current_streak_days ?? 0;
    const best = fs.longest_streak_days ?? 0;
    const sleep7 = fs.avg_sleep_7d != null ? `${{fs.avg_sleep_7d}}h` : "—";
    const sleepGoal = fg.daily_sleep_goal || 7.5;
    const bed7 = fs.avg_bedtime_7d || "—";
    const bedGoal = fg.target_bedtime || "00:00";
    const cons7 = fs.avg_sleep_consistency_7d != null ? `${{fs.avg_sleep_consistency_7d}}%` : "—";
    const drift = fs.bedtime_drift_min;
    const driftTxt = drift == null ? "" : (drift > 15 ? ` (+${{drift}}m late)` : (drift < -15 ? ` (${{drift}}m early)` : " (on time)"));

    document.getElementById("t5-kpis").innerHTML =
      `<div class="k"><span class="caps">Workouts &amp; Strength</span><b class="${{wkCnt >= wkTarget && wkStr >= wkStrTarget ? "up" : "warn"}}">${{wkCnt}}/${{wkTarget}} wk · ${{wkStr}}/${{wkStrTarget}} str</b><small>30d: ${{fs.d30_workouts ?? 0}} total · ${{fs.d30_strength_workouts ?? 0}} strength · Streak ${{streak}}d (best ${{best}}d)</small></div>` +
      `<div class="k"><span class="caps">Active Minutes vs Goal</span><b class="${{wkMin >= wkGoal ? "up" : "warn"}}">${{wkMin}} / ${{wkGoal}} min (${{Math.round(wkPct)}}%)</b>${{FitFormat.progressBar(wkPct, wkMin >= wkGoal)}}<small>7d: ${{fs.d7_minutes ?? 0}} min · 30d: ${{FitFormat.hm(fs.d30_minutes ?? 0)}}</small></div>` +
      `<div class="k"><span class="caps">Weight Trend</span><b class="${{wt != null ? "" : "warn"}}">${{wt != null ? wt + " lbs" : "—"}}</b><small>7d: <span class="${{d7.cls}}">${{d7.text}}</span> · 30d: <span class="${{d30.cls}}">${{d30.text}}</span>${{fg.target_weight_lbs != null ? " · Goal " + fg.target_weight_lbs : " · Trend only"}}</small></div>` +
      `<div class="k"><span class="caps">Sleep &amp; Bedtime Consistency</span><b class="${{fs.avg_sleep_7d != null && fs.avg_sleep_7d >= sleepGoal ? "up" : "warn"}}">${{sleep7}} / ${{sleepGoal}}h</b><small>Bed ${{bed7}} vs ${{bedGoal}}${{driftTxt}} · Cons ${{cons7}}</small></div>`;

    const rec = fs.latest_recovery_pct;
    const hrv = fs.latest_hrv_ms;
    const rhr = fs.latest_rhr_bpm;
    const strain = fs.latest_day_strain;
    const sp7 = fs.avg_sleep_perf_7d != null ? `${{fs.avg_sleep_perf_7d}}%` : "—";
    document.getElementById("t5-bio-kpis").innerHTML =
      `<div class="k"><span class="caps">WHOOP Recovery</span><b class="${{FitFormat.recoveryClass(rec)}}">${{rec != null ? rec + "%" : "—"}}</b><small>${{fs.latest_recovery_date || "No WHOOP cycle"}} · Sleep Perf ${{sp7}}</small></div>` +
      `<div class="k"><span class="caps">Heart Rate Variability (HRV)</span><b>${{hrv != null ? hrv + " ms" : "—"}}</b><small>7d Avg: ${{fs.avg_hrv_7d ?? "—"}} ms · 30d: ${{fs.avg_hrv_30d ?? "—"}} ms</small></div>` +
      `<div class="k"><span class="caps">Resting Heart Rate</span><b>${{rhr != null ? rhr + " bpm" : "—"}}</b><small>7d Avg: ${{fs.avg_rhr_7d ?? "—"}} bpm · 30d: ${{fs.avg_rhr_30d ?? "—"}} bpm</small></div>` +
      `<div class="k"><span class="caps">Wake Rhythm &amp; Strain</span><b class="warn">Wake ${{fs.avg_wake_7d || "—"}}</b><small>Latest Strain: ${{strain ?? "—"}} · 7d Avg: ${{fs.avg_strain_7d ?? "—"}}</small></div>`;

    const b = fs.baseline_90d || {{}};
    const cmdSum = document.getElementById("fit-cmd-summary");
    if (cmdSum) {{
      cmdSum.textContent = `${{fs.total_workouts ?? 0}} WORKOUTS · ${{fs.total_entries ?? 0}} RECORDS · 90D AVG: ${{b.minutes_per_week ?? 0}}M/WK (${{b.workouts_per_week ?? 0}}X/WK)`;
    }}
    const baseBanner = document.getElementById("fit-baseline-banner");
    if (baseBanner) {{
      baseBanner.textContent = `Your 90-Day WHOOP Baseline: ${{b.workouts_per_week ?? 0}} workouts/wk · ${{b.minutes_per_week ?? 0}} active min/wk · ${{b.calories_per_day ?? 0}} active kcal/day · ${{b.avg_sleep_hours ?? "—"}}h sleep · ${{b.avg_hrv_ms ?? "—"}} ms HRV`;
    }}

    this._syncGoalsInputs(fg);
    this._renderAllViews();
    this.oracle?._syncLockMeta();
  }}
}}

class InteractiveTableController {{
  constructor(cfg) {{
    this.table = document.getElementById(cfg.tableId);
    this.searchEl = cfg.searchId ? document.getElementById(cfg.searchId) : null;
    this.cntEl = cfg.cntId ? document.getElementById(cfg.cntId) : null;
    this.columns = cfg.columns;
    this.emptyMsg = cfg.emptyMsg || "No records yet.";
    this.onLockChange = cfg.onLockChange || null;
    this.rows = [];
    this.sortCol = cfg.defaultSort || 0;
    this.sortDir = cfg.defaultDir || -1;
    this.query = "";
    this.chipFilters = new Map();
    this.lockedKeys = new Set();
    this._bindEvents();
  }}

  _bindEvents() {{
    this.searchEl?.addEventListener("input", () => {{
      this.query = (this.searchEl.value || "").trim().toLowerCase();
      this.render();
    }});
    this.searchEl?.addEventListener("keydown", e => {{
      if (e.key === "Escape" && this.searchEl.value) {{
        this.searchEl.value = "";
        this.query = "";
        this.render();
      }}
    }});
    this.table?.addEventListener("click", e => {{
      const th = e.target.closest("th[data-col-idx]");
      if (th) {{
        const idx = Number(th.dataset.colIdx);
        if (this.sortCol === idx) this.sortDir *= -1;
        else {{
          this.sortCol = idx;
          this.sortDir = this.columns[idx]?.num ? -1 : 1;
        }}
        this.render();
        return;
      }}
      const lockBtn = e.target.closest("[data-tbl-lock]");
      if (lockBtn) {{
        const key = lockBtn.dataset.tblLock;
        if (this.lockedKeys.has(key)) this.lockedKeys.delete(key);
        else this.lockedKeys.add(key);
        this.render();
        this.onLockChange?.();
      }}
    }});
  }}

  toggleChip(key, fn) {{
    if (this.chipFilters.has(key)) this.chipFilters.delete(key);
    else this.chipFilters.set(key, fn);
    this.render();
    return this.chipFilters.has(key);
  }}

  setRows(rows) {{
    this.rows = Array.isArray(rows) ? rows : [];
    this.render();
  }}

  getFilteredRows() {{
    let list = this.rows;
    for (const fn of this.chipFilters.values()) list = list.filter(fn);
    if (this.query) {{
      list = list.filter(r => this.columns.some(c => String(c.raw(r) ?? "").toLowerCase().includes(this.query)));
    }}
    const col = this.columns[this.sortCol];
    if (col) {{
      list = list.slice().sort((a, b) => {{
        const va = col.val ? col.val(a) : col.raw(a);
        const vb = col.val ? col.val(b) : col.raw(b);
        if (va == null && vb == null) return 0;
        if (va == null) return 1;
        if (vb == null) return -1;
        if (typeof va === "number" && typeof vb === "number") return (va - vb) * this.sortDir;
        return String(va).localeCompare(String(vb)) * this.sortDir;
      }});
    }}
    return list;
  }}

  getLockedRows() {{
    if (!this.lockedKeys.size) return [];
    return this.rows.filter((r, i) => this.lockedKeys.has(String(r._key ?? i)));
  }}

  clearLocked() {{
    this.lockedKeys.clear();
    this.render();
  }}

  render() {{
    if (!this.table) return;
    const filtered = this.getFilteredRows();
    if (this.cntEl) this.cntEl.textContent = `${{filtered.length}} / ${{this.rows.length}}`;
    if (!filtered.length) {{
      this.table.innerHTML = `<tbody><tr><td>${{Formatters.esc(this.emptyMsg)}}</td></tr></tbody>`;
      return;
    }}
    const head = "<thead><tr><th>PICK</th>" + this.columns.map((c, idx) => {{
      const active = this.sortCol === idx;
      const arrow = active ? (this.sortDir > 0 ? " &#9652;" : " &#9662;") : "";
      return `<th class="th-sort ${{active ? "active" : ""}}" data-col-idx="${{idx}}">${{Formatters.esc(c.label)}}${{arrow}}</th>`;
    }}).join("") + "</tr></thead>";
    const body = "<tbody>" + filtered.map((r, i) => {{
      const key = String(r._key ?? i);
      const locked = this.lockedKeys.has(key);
      const cells = this.columns.map(c => `<td>${{c.html ? c.html(r) : Formatters.esc(c.raw(r))}}</td>`).join("");
      return `<tr class="${{locked ? "fit-row-locked" : ""}}"><td><button type="button" class="fit-lock-btn ${{locked ? "active" : ""}}" data-tbl-lock="${{Formatters.esc(key)}}" title="Pin row as Ask AI context" aria-label="Pin row as Ask AI context">${{locked ? "&#10003;" : "+"}}</button></td>${{cells}}</tr>`;
    }}).join("") + "</tbody>";
    this.table.innerHTML = head + body;
  }}
}}

class ConsoleOracleHud {{
  constructor(scope, getContextFn) {{
    this.scope = scope;
    this.getContext = getContextFn;
    this.panel = document.getElementById(`co-hud-${{scope}}`);
    if (!this.panel) return;
    this.eyeEl = this.panel.querySelector("[data-co-eye]");
    this.pickMeta = this.panel.querySelector("[data-co-pick-meta]");
    this.engineEl = this.panel.querySelector("[data-co-engine]");
    this.clearBtn = this.panel.querySelector("[data-co-clear]");
    this.inputEl = this.panel.querySelector("[data-co-input]");
    this.outEl = this.panel.querySelector("[data-co-out]");
    this._bindEvents();
  }}

  _bindEvents() {{
    document.querySelectorAll(`[data-open-oracle="${{this.scope}}"]`).forEach(btn => {{
      btn.addEventListener("click", () => this.toggle());
    }});
    this.panel.querySelector("[data-co-close]")?.addEventListener("click", () => this.close());
    this.panel.querySelector("[data-co-form]")?.addEventListener("submit", e => {{
      e.preventDefault();
      this.ask(this.inputEl?.value || "");
    }});
    this.panel.querySelectorAll("[data-co-prompt]").forEach(btn => {{
      btn.addEventListener("click", () => {{
        if (this.inputEl) this.inputEl.value = btn.dataset.coPrompt;
        this.ask(btn.dataset.coPrompt);
      }});
    }});
    this.clearBtn?.addEventListener("click", () => {{
      this.getContext().clearLocked?.();
      this.syncMeta();
    }});
  }}

  toggle() {{
    if (this.panel.classList.contains("open")) this.close();
    else this.open(true);
  }}

  open(autoRun = false) {{
    this.panel.classList.add("open");
    this.syncMeta();
    if (autoRun) this.ask(this.inputEl?.value || "");
  }}

  close() {{
    this.panel.classList.remove("open");
  }}

  syncMeta() {{
    if (!this.panel) return;
    const ctx = this.getContext();
    const picked = (ctx.pickedRows || []).length;
    if (this.pickMeta) this.pickMeta.textContent = picked ? `CHECKED (${{picked}})` : "ALL VISIBLE";
    if (this.clearBtn) this.clearBtn.style.display = picked ? "inline-flex" : "none";
    const info = ctx.oracleInfo || {{}};
    if (this.engineEl && info.gemini_configured && !this.outEl?.querySelector(".oracle-cards")) {{
      this.engineEl.textContent = `${{(info.model || "gemini-3.5-flash-lite").toUpperCase()}} READY`;
      this.engineEl.style.color = "var(--green)";
    }}
  }}

  async ask(question) {{
    const ctx = this.getContext();
    this.panel.classList.add("open");
    this.eyeEl?.classList.add("scanning");
    this.outEl.innerHTML = `<div class="oracle-scan"></div><div class="oracle-signal">Checking ${{Formatters.esc(this.scope)}} data...</div>`;
    try {{
      const sel = window.getSelection ? window.getSelection().toString().trim().slice(0, 3000) : "";
      const resp = await fetch("/console/ask", {{
        method: "POST",
        headers: {{"Content-Type": "application/json"}},
        body: JSON.stringify({{
          scope: this.scope,
          question,
          selected_rows: ctx.pickedRows?.length ? ctx.pickedRows : ctx.visibleRows,
          selection_text: sel,
          filter_context: ctx.filterContext || {{}},
        }}),
      }});
      const data = await resp.json();
      if (!resp.ok || !data.ok) throw new Error(data.error || "Ask AI failed");
      if (this.engineEl) {{
        this.engineEl.textContent = data.backend === "gemini" ? (data.model || "GEMINI 3.5 FLASH-LITE").toUpperCase() : "BUILT-IN SUMMARY";
        this.engineEl.style.color = data.backend === "gemini" ? "var(--green)" : "var(--dim)";
      }}
      const cards = (data.cards || []).map(c =>
        `<div class="oracle-card"><span class="caps">${{Formatters.esc(c.label)}}</span><b class="${{Formatters.esc(c.cls || "")}}">${{Formatters.esc(c.value)}}</b></div>`
      ).join("");
      const bullets = (data.bullets || []).map(b => `<li>${{Formatters.esc(b)}}</li>`).join("");
      this.outEl.innerHTML =
        (cards ? `<div class="oracle-cards">${{cards}}</div>` : "") +
        `<div class="oracle-signal">${{Formatters.esc(data.headline || "")}}</div>` +
        (bullets ? `<ul class="oracle-bullets">${{bullets}}</ul>` : "") +
        (data.directive ? `<div class="oracle-directive"><b>NEXT:</b> ${{Formatters.esc(data.directive)}}</div>` : "") +
        `<div class="caps mono" style="color:var(--dim)">${{Formatters.esc(data.note || "")}} · ${{data.latency_ms || 1}}ms</div>`;
    }} catch (err) {{
      this.outEl.innerHTML = `<div class="dn">${{Formatters.esc(err.message)}}</div>`;
    }} finally {{
      if (askBtn) {{ askBtn.disabled = false; askBtn.textContent = askOrig; }}
      this.eyeEl?.classList.remove("scanning");
    }}
  }}
}}

class ConsoleApp {{
  constructor(initialReport, initialConsole) {{
    this.report = initialReport;
    this.consoleState = initialConsole;
    this.router = new PageRouter(initialConsole.pages || []);
    this.modal = new TileModalController(newState => {{
      this.consoleState = newState;
      this.hydrate();
    }});
    this.grid = new TileGridController(this.router, this.modal, newState => {{
      this.consoleState = newState;
      this.hydrate();
    }});
    this.grid.onInboxChange = () => this.refreshBriefing(false);
    this.fitDash = new FitDashboardController(() => this.consoleState, newState => {{
      this.consoleState = newState;
      this.hydrate();
      this.refreshBriefing(true);
    }});
    const banner = document.getElementById("jarvis-banner");
    const narrow = matchMedia("(max-width:1100px)");
    const positionBanner = () => {{
      const parent = document.querySelector(narrow.matches ? ".os-shell" : "#view-home");
      if (parent && banner && banner.parentElement !== parent) parent.prepend(banner);
      if (banner) banner.hidden = this.router.current !== "home";
    }};
    narrow.addEventListener("change", positionBanner);
    positionBanner();
    this.router.onTabChange = tab => {{
      positionBanner();
      if (tab === "fit-dash") requestAnimationFrame(() => this.fitDash.redrawCharts());
    }};
    let resizeTmr = null;
    window.addEventListener("resize", () => {{
      clearTimeout(resizeTmr);
      resizeTmr = setTimeout(() => {{
        if (this.router.current === "fit-dash") this.fitDash.redrawCharts();
      }}, 90);
    }});
    this._tables = {{}};
    this._oracles = {{}};
    this._bindEmbeddedViews();
    this._initTablesAndOracles();
    this.focusRequest = 0;
    this.focusToggle = document.getElementById("focus-toggle");
    this.focusStatus = document.getElementById("focus-status");
    if (typeof initialConsole.focus?.enabled === "boolean") {{
      this.focusEnabled = initialConsole.focus.enabled;
      this._applyFocus(this.focusEnabled);
      this.focusStatus.textContent = this.focusEnabled ? "ON" : "OFF";
      this.focusToggle.disabled = false;
    }}
    this.focusToggle.addEventListener("click", () => this.syncFocus(!this.focusEnabled));
    this.fleetFilter = "all";
    document.querySelectorAll("[data-fleet-filter]").forEach(btn => btn.addEventListener("click", () => {{
      this.fleetFilter = btn.dataset.fleetFilter;
      document.querySelectorAll("[data-fleet-filter]").forEach(filter => {{
        filter.classList.toggle("active", filter === btn);
        filter.setAttribute("aria-pressed", String(filter === btn));
      }});
      this._hydrateFleet();
    }}));
    document.querySelectorAll("[data-copy-snippet]").forEach(btn => btn.addEventListener("click", async () => {{
      const code = btn.closest(".snippet-row").querySelector("code");
      const status = document.getElementById("snippet-status");
      try {{
        await navigator.clipboard.writeText(code.textContent);
        status.textContent = "Copied to clipboard";
      }} catch {{
        const range = document.createRange();
        range.selectNodeContents(code);
        const selection = window.getSelection();
        selection.removeAllRanges();
        selection.addRange(range);
        status.textContent = "Command selected. Copy it to paste into Termius.";
      }}
    }}));
  }}

  _initTablesAndOracles() {{
    const syncScope = scope => this._oracles[scope]?.syncMeta();
    this._tables.cohort = new InteractiveTableController({{
      tableId: "t1-cohort", searchId: "t1-cohort-search", cntId: "t1-cohort-cnt",
      defaultSort: 2, defaultDir: -1, emptyMsg: "4-Fund Mix Test (SPY, IWM, EFA, VWO + cash controls) starts Monday, Dec 7 at 5:20 PM ET.",
      onLockChange: () => syncScope("trading"),
      columns: [
        {{label: "Fund", raw: r => r.arm}},
        {{label: "Date", raw: r => r.session}},
        {{label: "Total Value", num: true, val: r => r.nav_cents, raw: r => Formatters.usd(r.nav_cents)}},
        {{label: "Free Cash", num: true, val: r => r.settled_cents, raw: r => Formatters.usd(r.settled_cents)}},
        {{label: "Pending", num: true, val: r => r.receivable_cents, raw: r => Formatters.usd(r.receivable_cents)}},
      ],
    }});
    this._tables.fills = new InteractiveTableController({{
      tableId: "t1-fills", searchId: "t1-fills-search", cntId: "t1-fills-cnt",
      defaultSort: 0, defaultDir: -1, emptyMsg: "No trades completed yet.",
      onLockChange: () => syncScope("trading"),
      columns: [
        {{label: "Date", raw: r => r.session}},
        {{label: "Account", raw: r => ARM_LABELS[r.portfolio] || r.portfolio}},
        {{label: "Action", raw: r => r.side}},
        {{label: "Shares", num: true, val: r => Number(r.shares || 0), raw: r => r.shares}},
        {{label: "Price", num: true, val: r => r.price_cents, raw: r => r.price_cents != null ? Formatters.usd(r.price_cents) : "—"}},
        {{label: "Fee", num: true, val: r => r.cost_cents, raw: r => r.cost_cents != null ? Formatters.usd(r.cost_cents) : "—"}},
      ],
    }});
    this._tables.lab = new InteractiveTableController({{
      tableId: "t2-tbl", searchId: "t2-search", cntId: "t2-cnt",
      defaultSort: 3, defaultDir: -1, emptyMsg: "No strategy tests recorded yet.",
      onLockChange: () => syncScope("lab"),
      columns: [
        {{label: "Test ID", raw: r => r.trial}},
        {{label: "Test Group", raw: r => CAMP_LABELS[r.campaign_id] || r.campaign_id}},
        {{label: "Profit/Loss", num: true, val: r => r.net_pnl_cents, raw: r => r.net_pnl_cents, html: r => `<span class="${{r.net_pnl_cents >= 0 ? "" : "dn"}}">${{Formatters.usd(r.net_pnl_cents)}}</span>`}},
        {{label: "Vs. Holding", num: true, val: r => r.excess_vs_bh_cents, raw: r => r.excess_vs_bh_cents, html: r => `<span class="${{r.excess_vs_bh_cents >= 0 ? "up" : "dn"}}">${{Formatters.usd(r.excess_vs_bh_cents)}}</span>`}},
        {{label: "Biggest Dip", num: true, val: r => r.max_drawdown_bps, raw: r => `${{(r.max_drawdown_bps / 100).toFixed(2)}}%`}},
        {{label: "Passed?", raw: r => r.passed_gate ? "YES" : "NO", html: r => r.passed_gate ? '<span class="up">YES</span>' : "NO"}},
      ],
    }});
    document.querySelector("[data-t2-chip='passed']")?.addEventListener("click", e => {{
      const on = this._tables.lab.toggleChip("passed", r => Boolean(r.passed_gate));
      e.currentTarget.classList.toggle("active", on);
    }});
    this._tables.edgar = new InteractiveTableController({{
      tableId: "t3-edgar", searchId: "t3-edgar-search", cntId: "t3-edgar-cnt",
      defaultSort: 2, defaultDir: -1, emptyMsg: "No SEC filings recorded yet.",
      onLockChange: () => syncScope("research"),
      columns: [
        {{label: "Stock", raw: r => r.symbol, html: r => `<b>${{Formatters.esc(r.symbol)}}</b>`}},
        {{label: "Form", raw: r => r.form}},
        {{label: "Filed Time", raw: r => r.acceptance_utc || r.filing_date, html: r => Formatters.esc(Formatters.time(r.acceptance_utc || r.filing_date))}},
        {{label: "Detail", raw: r => r.title, html: r => `<span class="clip-wide" title="${{Formatters.esc(r.title)}}">${{Formatters.esc(r.title)}}</span>`}},
      ],
    }});
    this._tables.news = new InteractiveTableController({{
      tableId: "t3-news", searchId: "t3-news-search", cntId: "t3-news-cnt",
      defaultSort: 0, defaultDir: 1, emptyMsg: "No recent stock headlines.",
      onLockChange: () => syncScope("research"),
      columns: [
        {{label: "Source", raw: r => r.publisher}},
        {{label: "Stocks", raw: r => (r.symbols || []).join(",")}},
        {{label: "Headline", raw: r => r.title, html: r => `<span class="clip-wide" title="${{Formatters.esc(r.title)}}">${{Formatters.esc(r.title)}}</span>`}},
      ],
    }});
    this._tables.signals = new InteractiveTableController({{
      tableId: "t3-signals", searchId: "t3-sig-search", cntId: "t3-sig-cnt",
      defaultSort: 4, defaultDir: -1, emptyMsg: "No news & filing takeaways generated yet.",
      onLockChange: () => syncScope("research"),
      columns: [
        {{label: "Stock", raw: r => r.symbol, html: r => `<b>${{Formatters.esc(r.symbol)}}</b>`}},
        {{label: "Signal", raw: r => r.direction, html: r => `<span class="${{r.direction === "bullish" ? "up" : r.direction === "bearish" ? "dn" : ""}}">${{Formatters.esc(r.direction === "bullish" ? "Positive" : r.direction === "bearish" ? "Negative" : "Neutral")}}</span>`}},
        {{label: "Confidence", num: true, val: r => r.confidence, raw: r => `${{r.confidence}}%`}},
        {{label: "Topic", raw: r => r.catalyst}},
        {{label: "Time", raw: r => r.available_utc, html: r => Formatters.esc(Formatters.time(r.available_utc))}},
        {{label: "Takeaway", raw: r => r.fact_summary, html: r => `<span class="clip-wide" title="${{Formatters.esc(r.fact_summary)}}">${{Formatters.esc(r.fact_summary)}}</span>`}},
      ],
    }});
    this._tables.tiles = new InteractiveTableController({{
      tableId: "t4-tiles", searchId: "t4-tiles-search", cntId: "t4-tiles-cnt",
      defaultSort: 0, defaultDir: 1, emptyMsg: "No tiles registered.",
      onLockChange: () => syncScope("ops"),
      columns: [
        {{label: "Tile", raw: r => r.title}},
        {{label: "Category", raw: r => (r.category || "").toUpperCase()}},
        {{label: "Host / Storage", raw: r => r.storage_label}},
        {{label: "Status", raw: r => (r.status || "").toUpperCase(), html: r => `<span class="${{r.status === "live" ? "up" : r.status === "issue" || r.status === "offline" ? "dn" : "warn"}}">${{Formatters.esc((r.status || "").toUpperCase())}}</span>`}},
      ],
    }});

    this._oracles.home = new ConsoleOracleHud("home", () => ({{visibleRows: [], pickedRows: [], oracleInfo: this.consoleState?.fit_oracle || {{}}}}));
    this._oracles.trading = new ConsoleOracleHud("trading", () => ({{
      visibleRows: this._tables.fills.getFilteredRows(),
      pickedRows: this._tables.fills.getLockedRows(),
      clearLocked: () => this._tables.fills.clearLocked(),
      oracleInfo: this.consoleState?.fit_oracle || {{}},
    }}));
    this._oracles.lab = new ConsoleOracleHud("lab", () => ({{
      visibleRows: this._tables.lab.getFilteredRows(),
      pickedRows: this._tables.lab.getLockedRows(),
      clearLocked: () => this._tables.lab.clearLocked(),
      oracleInfo: this.consoleState?.fit_oracle || {{}},
    }}));
    this._oracles.research = new ConsoleOracleHud("research", () => ({{
      visibleRows: [...this._tables.edgar.getFilteredRows().slice(0, 15), ...this._tables.signals.getFilteredRows().slice(0, 15)],
      pickedRows: [...this._tables.edgar.getLockedRows(), ...this._tables.news.getLockedRows(), ...this._tables.signals.getLockedRows()],
      clearLocked: () => {{ this._tables.edgar.clearLocked(); this._tables.news.clearLocked(); this._tables.signals.clearLocked(); }},
      oracleInfo: this.consoleState?.fit_oracle || {{}},
    }}));
    this._oracles.ops = new ConsoleOracleHud("ops", () => ({{
      visibleRows: this._tables.tiles.getFilteredRows(),
      pickedRows: this._tables.tiles.getLockedRows(),
      clearLocked: () => this._tables.tiles.clearLocked(),
      oracleInfo: this.consoleState?.fit_oracle || {{}},
    }}));
  }}

  _bindEmbeddedViews() {{
    document.addEventListener("keydown", e => {{
      if (e.key === "Escape") {{
        ["tile-modal-backdrop", "fit-entry-modal-backdrop", "fit-goals-modal-backdrop", "fit-import-modal-backdrop", "fit-parse-modal-backdrop"].forEach(id => {{
          document.getElementById(id)?.classList.remove("open");
        }});
      }}
    }});

    const briefPanel = document.getElementById("home-brief-panel");
    const briefBtn = document.getElementById("home-brief-btn");
    briefBtn?.addEventListener("click", () => {{
      const open = briefPanel?.classList.toggle("open");
      briefBtn.setAttribute("aria-expanded", String(open));
      if (open) this.refreshBriefing(false);
    }});
    document.getElementById("home-brief-refresh")?.addEventListener("click", () => this.refreshBriefing(true));
    document.getElementById("home-brief-close")?.addEventListener("click", () => {{
      briefPanel?.classList.remove("open");
      briefBtn?.setAttribute("aria-expanded", "false");
      briefBtn?.focus();
    }});
    const lockBtn = document.getElementById("lock-btn");
    if (lockBtn && this.consoleState?.auth_enabled) lockBtn.style.display = "inline-flex";
    lockBtn?.addEventListener("click", async () => {{
      await fetch("/auth/logout", {{method: "POST"}}).catch(() => {{}});
      location.reload();
    }});
    this.refreshBriefing(false);

    // Quick Log / Photo parser on #fit-dash
    const parseBackdrop = document.getElementById("fit-parse-modal-backdrop");
    document.getElementById("fit-open-parse-btn")?.addEventListener("click", () => {{
      document.getElementById("fit-parse-err").textContent = "";
      parseBackdrop?.classList.add("open");
    }});
    document.getElementById("fit-parse-cancel")?.addEventListener("click", () => parseBackdrop?.classList.remove("open"));
    parseBackdrop?.addEventListener("click", e => {{ if (e.target === parseBackdrop) parseBackdrop.classList.remove("open"); }});
    document.getElementById("fit-parse-form")?.addEventListener("submit", async e => {{
      e.preventDefault();
      const errEl = document.getElementById("fit-parse-err");
      errEl.textContent = "";
      const text = (document.getElementById("fit-parse-text")?.value || "").trim();
      const file = document.getElementById("fit-parse-file")?.files?.[0];
      let image_b64 = "", image_mime = "image/jpeg";
      if (file) {{
        image_mime = file.type || "image/jpeg";
        image_b64 = await new Promise((resolve, reject) => {{
          const r = new FileReader();
          r.onload = () => resolve(String(r.result || ""));
          r.onerror = () => reject(new Error("Could not read image"));
          r.readAsDataURL(file);
        }});
      }}
      const parseBtn = parseForm.querySelector("button[type='submit']");
      const parseOrig = parseBtn ? parseBtn.textContent : "";
      if (parseBtn) {{ parseBtn.disabled = true; parseBtn.textContent = "Parsing..."; }}
      try {{
        const resp = await fetch("/console/fit/parse", {{
          method: "POST",
          headers: {{"Content-Type": "application/json"}},
          body: JSON.stringify({{text, image_b64, image_mime}}),
        }});
        const data = await resp.json();
        if (!resp.ok || !data.ok) throw new Error(data.error || "Could not extract entry");
        parseBackdrop?.classList.remove("open");
        this.fitDash.openEntryModal(data.entry);
      }} catch (err) {{
        errEl.textContent = err.message;
      }} finally {{
        if (parseBtn) {{ parseBtn.disabled = false; parseBtn.textContent = parseOrig; }}
      }}
    }});
  }}

  hydrate() {{
    const r = this.report || {{}};
    const alerts = r.alerts || [];
    const pill = document.getElementById("sys-pill");
    const okTxt = r.status === "OK" ? "SYSTEM OK" : "SYSTEM ISSUE";
    pill.textContent = `${{okTxt}} · ${{alerts.length}} ISSUES`;
    pill.className = "status-pill mono " + (r.status === "OK" ? "ok" : "bad");

    const fwd = (r.paper || {{}}).forward_iex || {{}};
    const eq = fwd.equity || [];
    const byName = Object.fromEntries(eq.map(e => [e.portfolio, e]));
    const strat = byName.strategy || {{equity_cents: 100000, settled_cents: 100000, shares: "0"}};
    const cash = byName.cash || {{equity_cents: 100000}};
    const bh = byName.buy_hold || {{equity_cents: 100000}};
    const pending = (r.paper || {{}}).pending_intents || [];
    const stratIntent = pending.find(p => p.portfolio === "strategy");
    const nextLabel = stratIntent ? (stratIntent.target_long ? "BUY SPY" : "MOVE TO CASH") : "NO CHANGE";

    const ext = this.consoleState.external || {{}};
    const srv = ext.server || {{}};
    const mc = ext.macro || {{}};
    const gh = ext.github || {{}};
    const sp = ext.sports || {{}};
    const fs = this.consoleState.fit_summary || {{}};
    const fg = this.consoleState.fit_goals || {{}};
    const wkMin = fs.week_minutes ?? 0;
    const wkGoal = fg.weekly_minutes_goal || 150;
    const recTxt = fs.latest_recovery_pct != null
      ? ` · <span class="${{FitFormat.recoveryClass(fs.latest_recovery_pct)}}">${{fs.latest_recovery_pct}}% REC</span>`
      : "";
    const wtTxt = fs.latest_weight_lbs != null ? ` · ${{fs.latest_weight_lbs}}lb` : "";
    const fitCls = wkMin >= wkGoal ? "up" : (wkMin > 0 ? "warn" : "");
    const wl = this.consoleState.watchlist || [];
    const lab = r.lab || {{}};
    const edgar = (r.research || {{}}).sec_edgar || {{}};
    const wlSeg = wl.slice(0, 5).map(w => {{
      const hasP = w.price_cents != null && w.price_cents > 0;
      const bps = w.change_bps || 0;
      const cls = !hasP ? "" : (bps >= 0 ? "up" : "dn");
      const pct = hasP ? ` <span class="${{cls}}">${{bps >= 0 ? "+" : ""}}${{(bps / 100).toFixed(2)}}%</span>` : "";
      return `<span><b>${{Formatters.esc(w.symbol)}}</b> ${{hasP ? Formatters.usd(w.price_cents) : "—"}}${{pct}}</span>`;
    }});
    const srvTxt = srv.mem_used_mb != null ? `${{srv.mem_used_mb}}/${{srv.mem_total_mb}}MB · LOAD ${{srv.load_1m ?? "—"}}` : "LIVE";
    const systemSegments = [
      `<span><b>SYS</b> <span class="${{r.status === "OK" ? "up" : "dn"}}">${{Formatters.esc(r.status || "OK")}}</span></span>`,
      `<span><b>AZURE VM</b> ${{Formatters.esc(srvTxt)}}</span>`,
    ];
    const refreshed = `<span><b>REFRESHED</b> ${{Formatters.esc(Formatters.time(r.generated_utc))}}</span>`;
    const segments = [
      ...systemSegments,
      `<span><b>NYSE</b> <span class="${{mc.market_state === "OPEN" ? "up" : "warn"}}">${{Formatters.esc(mc.market_state || "—")}}</span> ${{Formatters.esc(mc.countdown || "")}}</span>`,
      ...wlSeg,
      `<span><b>BOT</b> ${{Formatters.usd(strat.equity_cents)}} (${{Formatters.esc(nextLabel)}})</span>`,
      `<span><b>LAB</b> ${{lab.passed || 0}}/${{lab.trials || 0}} PASSED</span>`,
      `<span><b>EDGAR</b> ${{edgar.filings_count || 0}}</span>`,
      `<span><b>GITHUB</b> @${{Formatters.esc(gh.target || "yale-morrow")}} (${{(gh.events || []).length}})</span>`,
      `<span><b>FIT</b> <span class="${{fitCls}}">${{wkMin}}/${{wkGoal}}m</span>${{recTxt}}${{Formatters.esc(wtTxt)}}</span>`,
      refreshed,
    ];
    const trackHtml = segments.join('<span class="ticker-sep">//</span>');
    document.getElementById("ticker").innerHTML =
      `<div class="ticker-track">${{trackHtml}}<span class="ticker-sep">//</span>${{trackHtml}}</div>` +
      `<div class="ticker-focus"><span class="focus-indicator">● FOCUS ON</span>${{systemSegments.join("")}}${{refreshed}}</div>`;
    document.getElementById("rail-meta").textContent = `${{(this.consoleState.tiles || []).length}} TILES · PORT 8817`;

    this.grid.update(this.consoleState, r);
    this._hydrateTrading(fwd, eq, strat, cash, bh, pending, nextLabel, r.cohort || {{}});
    this._hydrateLab(r.lab || {{}});
    this._hydrateResearch(r.research || {{}}, r.ai_signals || {{}});
    this._hydrateOps(r, alerts);
    this.fitDash.hydrate(this.consoleState);
    Object.values(this._oracles).forEach(o => o.syncMeta());
  }}

  _hydrateTrading(fwd, eq, strat, cash, bh, pending, nextLabel, coh) {{
    const diff = strat.equity_cents - cash.equity_cents;
    document.getElementById("t1-kpis").innerHTML =
      `<div class="k"><span class="caps">Bot Account</span><b class="${{diff >= 0 ? "up" : "dn"}}">${{Formatters.usd(strat.equity_cents)}}</b><small>${{Formatters.usd(diff)}} vs cash</small></div>` +
      `<div class="k"><span class="caps">Untouched Cash</span><b class="up">${{Formatters.usd(cash.equity_cents)}}</b><small>Safe baseline</small></div>` +
      `<div class="k"><span class="caps">Just Holding SPY</span><b>${{Formatters.usd(bh.equity_cents)}}</b><small>${{Formatters.esc(bh.shares || 0)}} share(s)</small></div>` +
      `<div class="k"><span class="caps">Next Market Open</span><b class="warn">${{Formatters.esc(nextLabel)}}</b><small>${{Formatters.esc(pending[0]?.session || "—")}}</small></div>`;

    const hist = fwd.equity_history || [];
    document.getElementById("t1-curve-meta").textContent = `${{hist.length}} DAYS · ${{fwd.fills_count || 0}} TRADES`;
    SvgChartRenderer.renderEquity(
      document.getElementById("t1-eq-svg"),
      hist,
      640,
      190,
      document.getElementById("t1-eq-readout")
    );

    TableRenderer.render(
      document.getElementById("t1-books"),
      ["Account", "Total Value", "Free Cash", "Next Move"],
      eq.map(e => {{
        const p = pending.find(x => x.portfolio === e.portfolio);
        const act = p ? (p.target_long ? '<span class="up">HOLD/BUY</span>' : '<span class="warn">TO CASH</span>') : "—";
        return [Formatters.esc(ARM_LABELS[e.portfolio] || e.portfolio), Formatters.usd(e.equity_cents), Formatters.usd(e.settled_cents), act];
      }}),
      "No accounts recorded."
    );

    const cohEq = coh.latest_equity || [];
    document.getElementById("t1-cohort-meta").textContent = cohEq.length ? `${{cohEq.length}} FUNDS ACTIVE` : "STARTS DEC 7";
    this._tables.cohort.setRows(cohEq.map((c, idx) => ({{...c, _key: c.arm || idx}})));

    const fills = (fwd.recent_fills || []).slice().reverse().map((f, idx) => ({{
      session: f.session || f[0] || "—",
      portfolio: f.portfolio || f[1] || "—",
      side: f.side || f[2] || "—",
      shares: f.shares ?? f[3] ?? "—",
      price_cents: f.price_cents ?? f[4] ?? null,
      cost_cents: f.cost_cents ?? f[5] ?? null,
      _key: `${{f.session || f[0] || idx}}-${{idx}}`,
    }}));
    document.getElementById("t1-fills-meta").textContent = `${{fwd.fills_count || 0}} TOTAL`;
    this._tables.fills.setRows(fills);
  }}

  _hydrateLab(lab) {{
    const trials = lab.top_trials || [];
    const bestEx = trials.length ? Math.max(...trials.map(t => t.excess_vs_bh_cents || 0)) : 0;
    const minDd = trials.length ? Math.min(...trials.map(t => t.max_drawdown_bps || 0)) : 0;
    document.getElementById("t2-kpis").innerHTML =
      `<div class="k"><span class="caps">Tests Run</span><b>${{lab.trials || 0}}</b><small>Past simulations</small></div>` +
      `<div class="k"><span class="caps">Passed</span><b class="warn">${{lab.passed || 0}} YES</b><small>Beat cash &amp; holding</small></div>` +
      `<div class="k"><span class="caps">Best vs Holding</span><b class="${{bestEx >= 0 ? "up" : "dn"}}">${{Formatters.usd(bestEx)}}</b><small>Extra profit/loss</small></div>` +
      `<div class="k"><span class="caps">Smallest Drop</span><b>${{(minDd / 100).toFixed(2)}}%</b><small>Biggest dip</small></div>`;
    SvgChartRenderer.renderLabBars(
      document.getElementById("t2-lab-svg"),
      trials,
      640,
      190,
      10,
      document.getElementById("t2-lab-readout")
    );
    this._tables.lab.setRows(trials.map((t, idx) => ({{...t, _key: t.trial || idx}})));
  }}

  _hydrateResearch(res, aiSig) {{
    const edgar = res.sec_edgar || {{}};
    const counts = res.item_counts || {{}};
    const totalItems = Object.values(counts).reduce((a, b) => a + b, 0);
    document.getElementById("t3-kpis").innerHTML =
      `<div class="k"><span class="caps">SEC Filings</span><b class="up">${{edgar.filings_count || 0}}</b><small>${{edgar.tracked_checked || 0}} companies · ${{edgar.errors || 0}} err</small></div>` +
      `<div class="k"><span class="caps">Stock News</span><b>${{counts["Alpaca news"] || 0}}</b><small>Watched tickers</small></div>` +
      `<div class="k"><span class="caps">Research Papers</span><b>${{counts["arXiv quantitative finance"] || 0}}</b><small>Public papers</small></div>` +
      `<div class="k"><span class="caps">All Saved Items</span><b>${{totalItems}}</b><small>Total database</small></div>`;

    this._tables.edgar.setRows((edgar.recent_filings || []).map((f, idx) => ({{...f, _key: `${{f.symbol}}-${{f.form}}-${{idx}}`}})));
    this._tables.news.setRows((res.recent_news || []).map((n, idx) => ({{...n, _key: `${{n.publisher}}-${{idx}}`}})));
    this._hydrateZyte(this.consoleState.external?.zyte);
    const feeds = (res.sources || []).map(s => [
      Formatters.esc(s.source),
      Formatters.age(s.age_hours),
      `<span class="${{s.error ? "dn" : "up"}}">${{s.error ? "ERROR" : "OK"}}</span>`,
    ]);
    TableRenderer.render(
      document.getElementById("t3-feeds"),
      ["Feed", "Updated", "Status"],
      feeds
    );
    const sigRows = aiSig.recent || [];
    document.getElementById("t3-sig-meta").textContent = `${{aiSig.count || 0}} PARSED · $${{((aiSig.total_cost_microcents || 0) / 1000000).toFixed(4)}} AI COST`;
    this._tables.signals.setRows(sigRows.map((s, idx) => ({{...s, _key: `${{s.symbol}}-${{idx}}`}})));
  }}

  _hydrateZyte(feed) {{
    const items = Array.isArray(feed?.items) ? feed.items.filter(item => item && typeof item === "object") : [];
    const status = {{
      zyte_live: "OK", cache: "CACHED", stale_cache: "STALE CACHE",
      unconfigured: "UNCONFIGURED", offline_fallback: "UNAVAILABLE",
    }}[feed?.source] || (feed ? (feed.ok ? "OK" : "UNAVAILABLE") : "WAITING FOR FIRST CHECK");
    const checked = feed?._fetched_utc ? ` · Checked ${{Formatters.time(feed._fetched_utc)}}` : "";
    const header = document.getElementById("zyte-status");
    header.classList.toggle("up", !!feed?.ok);
    header.classList.toggle("warn", !!feed && !feed.ok);
    header.textContent = `${{status}} · ${{items.length}} ${{items.length === 1 ? "item" : "items"}}${{checked}}`;

    const panel = document.getElementById("zyte-catalysts");
    if (!items.length) {{
      panel.innerHTML = `<p class="zyte-message">${{feed?.ok ? "The latest checked job returned no catalysts." : "No catalysts available."}}</p>`;
      return;
    }}
    const rows = items.map(item => ({{item, date: Date.parse(item.published_utc) || Date.parse(item.fetched_utc)}}))
      .sort((a, b) => (b.date || 0) - (a.date || 0)).slice(0, 5);
    const list = rows.map(({{item, date}}) => {{
      const title = Formatters.esc(item.title || "Untitled catalyst");
      const url = Formatters.webUrl(item.source_url);
      const link = url ? `<a href="${{Formatters.esc(url)}}" target="_blank" rel="noopener noreferrer">${{title}}</a>` : title;
      const category = Formatters.esc(String(item.category || "general").replace(/[_-]+/g, " "));
      const iso = Number.isFinite(date) ? new Date(date).toISOString() : "";
      return `<li><span class="zyte-title">${{link}}</span><span class="tile-badge mono">${{category}}</span>` +
        (iso ? `<time class="mono" datetime="${{iso}}">${{Formatters.esc(Formatters.time(iso))}}</time>` : "") + "</li>";
    }}).join("");
    const note = feed.source === "stale_cache" ? `<p class="zyte-message">Refresh unavailable. Showing saved catalysts.</p>` : "";
    panel.innerHTML = `${{note}}<ul class="zyte-list">${{list}}</ul>`;
  }}

  _hydrateOps(r, alerts) {{
    const latest = (r.paper || {{}}).latest_run || {{}};
    const newsAge = ((r.research || {{}}).market_news || {{}}).age_hours;
    const stuck = ((r.paper || {{}}).unconfirmed_intents || []).length;
    document.getElementById("t4-kpis").innerHTML =
      `<div class="k"><span class="caps">System Status</span><b class="${{r.status === "OK" ? "up" : "dn"}}">${{Formatters.esc(r.status)}}</b><small>${{alerts.length}} issues</small></div>` +
      `<div class="k"><span class="caps">Last Bot Run</span><b>${{Formatters.age(latest.age_hours)}}</b><small>${{Formatters.esc(latest.status || "—")}}</small></div>` +
      `<div class="k"><span class="caps">Last News Check</span><b class="up">${{Formatters.age(newsAge)}}</b><small>Runs every 2h</small></div>` +
      `<div class="k"><span class="caps">Waiting Orders</span><b class="${{stuck ? "dn" : "up"}}">${{stuck}}</b><small>Pending confirmation</small></div>`;
    const cloud = this.consoleState.cloud_stack || {{}};
    document.getElementById("t4-cloud-stack").innerHTML = [
      ["azure_blob", "Azure Blob Backup"], ["honeybadger", "Honeybadger Watchdog"],
      ["doppler", "Doppler Vault"], ["zyte", "Zyte Spider"],
    ].map(([key, label]) => {{
      const configured = cloud[key] === true;
      return `<li>${{label}} <span class="tile-badge mono ${{configured ? "live" : "standby"}}">${{configured ? "Configured" : "Standby"}}</span></li>`;
    }}).join("");
    TableRenderer.render(
      document.getElementById("t4-alerts"),
      ["Level", "Type", "Details"],
      alerts.map(a => [
        `<span class="dn">${{Formatters.esc(a.level)}}</span>`,
        Formatters.esc(a.code),
        `<span class="clip-wide" title="${{Formatters.esc(a.message)}}">${{Formatters.esc(a.message)}}</span>`,
      ]),
      "Everything is running normally with zero warnings."
    );
    this._tables.tiles.setRows((this.consoleState.tiles || []).map(t => ({{...t, _key: t.tile_id}})));
    this._hydrateFleet();
    const devs = this.consoleState.devices || [];
    const onCnt = devs.filter(d => d.online).length;
    const fleetMeta = document.getElementById("t4-fleet-meta");
    if (fleetMeta) fleetMeta.textContent = devs.length ? `${{onCnt}}/${{devs.length}} ONLINE` : "TAILSCALE HEARTBEAT";
    TableRenderer.render(
      document.getElementById("t4-fleet"),
      ["Device", "Status", "CPU / RAM", "GPU / Temp", "Disk Free", "Top / Ports", "Last Seen"],
      devs.map(d => {{
        const gpu = d.gpu_name ? `${{Formatters.esc(d.gpu_name)}} (${{d.gpu_util_pct ?? 0}}% · ${{d.gpu_temp_c ?? "—"}}°C)` : "—";
        const procs = (d.top_processes || []).slice(0, 2).map(p => p.name).join(", ");
        const ports = (d.dev_ports || []).slice(0, 2).map(p => `:${{p.port}}`).join(" ");
        return [
          `<b>${{Formatters.esc(d.role || d.hostname)}}</b><br><small style="color:var(--dim)">${{Formatters.esc(d.hostname || d.device_id)}}</small>`,
          `<span class="${{d.online ? "up" : ""}}">${{d.online ? "ONLINE" : "OFFLINE"}}</span>`,
          `${{d.cpu_pct ?? 0}}% · ${{d.ram_used_gb ?? 0}}/${{d.ram_total_gb ?? 0}} GB`,
          gpu,
          `${{d.disk_free_gb ?? 0}} GB`,
          Formatters.esc([procs, ports].filter(Boolean).join(" · ") || "—"),
          Formatters.esc(d.last_seen_label || "—"),
        ];
      }}),
      "No device heartbeats received yet. Run device_agent.py on PC or Laptop."
    );
  }}

  _hydrateFleet() {{
    const fleet = this.consoleState.fleet || [];
    const legacy = new Map((this.consoleState.devices || []).map(d => [d.device_id, d]));
    const cards = fleet.filter(d => {{
      if (this.fleetFilter === "all") return true;
      const hints = [d.device_id, d.label, d.conn_type, d.poll_mode, legacy.get(d.device_id)?.os_name].join(" ");
      if (this.fleetFilter === "ios") return /iphone|\\bios\\b|shortcut/i.test(hints);
      if (this.fleetFilter === "server") return /ubuntu|linux|droplet|server/i.test(hints);
      return /windows|surface/i.test(hints);
    }});
    document.getElementById("fleet-status").textContent = `${{cards.length}} of ${{fleet.length}} reporting devices`;
    document.getElementById("fleet-cards").innerHTML = cards.map(d => {{
      const metrics = [
        ["CPU", d.cpu_pct, "%"], ["RAM", d.ram_pct, "%"], ["GPU", d.gpu_temp_c, "°C"],
        ["VRAM", d.vram_used_gb, d.vram_total_gb == null ? " GB" : ` / ${{d.vram_total_gb}} GB`],
        ["Disk", d.disk_pct, "%"], ["Battery", d.battery_pct, d.charging ? "% (charging)" : "%"],
      ].filter(([, value]) => Number.isFinite(value))
        .map(([label, value, unit]) => `${{label}} ${{value}}${{unit}}`).join(" · ");
      const live = d.status === "LIVE";
      const status = live && d.poll_mode !== "15s" ? "CHECKED IN" : d.status;
      return `<article class="fleet-card mono">
        <div class="pane-t"><strong>${{Formatters.esc(d.label || d.device_id)}}</strong>
          <span class="${{live ? "up" : "warn"}}">${{Formatters.esc(status)}}</span></div>
        <p>${{Formatters.esc([d.conn_type, d.poll_mode].filter(Boolean).join(" · "))}}</p>
        <p>${{Formatters.esc(metrics || "No metrics reported")}}</p>
        <p>Last check-in ${{Formatters.esc(Formatters.time(d.updated_utc))}}</p>
      </article>`;
    }}).join("") || (fleet.length ? "No devices match this filter." : "Waiting for device heartbeats.");
  }}

  _applyFocus(enabled) {{
    document.body.classList.toggle("focus-mode", enabled);
    this.focusToggle.setAttribute("aria-pressed", String(enabled));
  }}

  async syncFocus(enabled) {{
    if (this.focusWriting) return;
    const writing = typeof enabled === "boolean";
    const request = ++this.focusRequest;
    if (writing) {{
      this.focusWriting = true;
      this.focusToggle.disabled = true;
      this._applyFocus(enabled);
      this.focusStatus.textContent = "Saving…";
    }}
    try {{
      const options = {{cache: "no-store", credentials: "same-origin"}};
      if (writing) {{
        options.method = "POST";
        options.headers = {{"Content-Type": "application/json"}};
        options.body = JSON.stringify({{enabled, scope: "all", updated_by: "web"}});
      }}
      const response = await fetch("/console/focus", options);
      if (!response.ok) throw new Error(`HTTP ${{response.status}}`);
      const data = await response.json();
      if (!data.ok || typeof data.focus?.enabled !== "boolean") throw new Error("Invalid response");
      if (request !== this.focusRequest) return;
      this.focusEnabled = data.focus.enabled;
      this._applyFocus(this.focusEnabled);
      const label = this.focusEnabled ? "ON" : "OFF";
      if (this.focusStatus.textContent !== label) this.focusStatus.textContent = label;
    }} catch {{
      if (request !== this.focusRequest) return;
      if (writing) this._applyFocus(this.focusEnabled === true);
      const last = this.focusEnabled === undefined ? "" : ` · last synced ${{this.focusEnabled ? "ON" : "OFF"}}`;
      this.focusStatus.textContent = (writing ? "Update could not be confirmed" : "Sync unavailable") + last;
    }} finally {{
      if (request === this.focusRequest) {{
        this.focusWriting = false;
        this.focusToggle.disabled = this.focusEnabled === undefined;
      }}
    }}
  }}

  async refreshBriefing(force = false) {{
    const body = document.getElementById("home-brief-body");
    const head = document.getElementById("home-brief-headline");
    if (!body || !head) return;
    if (this.briefPending) {{ this.briefQueued = true; return; }}
    this.briefPending = true;
    try {{
      const resp = await fetch("/api/briefing/jarvis" + (force ? "?force=1" : ""), {{cache:"no-store"}});
      const data = await resp.json();
      if (!resp.ok || !data.ok) throw new Error("Briefing unavailable");
      const routes = {{trading_paper:"trading", paper_cohort:"trading", hypothesis_lab:"lab",
        sec_edgar:"research", ai_signals:"research", fit_analytics:"fit-dash",
        fit_oracle:"fit-dash", lab_offload_runner:"lab", inbox:"home"}};
      const render = () => {{
        const watchOpen = body.querySelector("details")?.open;
        const calls = data.triage.needs_call;
        const grid = document.createElement("div");
        grid.className = "jarvis-grid";
        for (const item of calls) {{
          const key = "jarvis:" + item.action_id + ":" + item.summary;
          const inbox = item.action_id === "review_inbox" && data.inbox;
          try {{ if (!inbox && Number(sessionStorage.getItem(key)) > Date.now()) continue; }} catch {{}}
          const card = document.createElement("article");
          card.className = "jarvis-call";
          card.dataset.action = item.action_id;
          for (const [tag, value] of [["strong", item.who], ["p", inbox ? item.summary + " " + inbox.body : data.contexts?.[item.action_id] || item.summary], ["div", item.decision]]) {{
            const node = document.createElement(tag);
            node.textContent = value;
            card.append(node);
          }}
          for (const label of (inbox ? ["Review", "Mark Done", "Snooze 1h"] : ["Review", "Snooze 1h"])) {{
            const button = document.createElement("button");
            button.type = "button";
            button.className = "tile-mini-btn";
            button.textContent = label;
            button.onclick = () => {{
              if (label === "Review") {{
                if (inbox) document.querySelector('.cat-btn[data-cat="all"]').click();
                this.router.go(routes[item.source] || "ops");
                if (item.action_id !== "review_inbox") document.querySelector(".view.active")?.scrollIntoView();
                if (item.action_id === "review_inbox") document.querySelector(".quick-inbox")?.scrollIntoView();
              }} else {{
                if (inbox) {{
                  this.grid.writeInbox(button, {{status:label === "Mark Done" ? "done" : "snoozed"}}, inbox.id);
                  return;
                }}
                try {{ sessionStorage.setItem(key, String(Date.now() + 3600000)); }}
                catch {{ button.textContent = "Storage unavailable"; return; }}
                render();
              }}
            }};
            card.append(button);
          }}
          grid.append(card);
        }}
        const hidden = calls.length - grid.childElementCount;
        head.textContent = data.headline + (hidden ? " · " + hidden + " snoozed" : "");
        const footer = document.createElement("div");
        footer.className = "jarvis-footer";
        footer.textContent = data.footer;
        body.replaceChildren(grid, footer);
        if (data.triage.watch.length) {{
          const watch = document.createElement("details");
          const label = document.createElement("summary");
          label.textContent = "Watch (" + data.triage.watch.length + ")";
          watch.open = Boolean(watchOpen);
          watch.append(label);
          for (const item of data.triage.watch) {{
            const row = document.createElement("div");
            row.textContent = item.who + " · " + item.summary;
            watch.append(row);
          }}
          body.append(watch);
        }}
      }};
      render();
    }} catch {{
      head.textContent = "Briefing unavailable";
      body.textContent = "Could not load decisions. Refresh to retry.";
    }} finally {{
      this.briefPending = false;
      if (this.briefQueued) {{ this.briefQueued = false; this.refreshBriefing(); }}
    }}
  }}

  async refresh() {{
    try {{
      const [sumResp, conResp] = await Promise.all([
        fetch("/summary", {{cache: "no-store"}}),
        fetch("/console/state", {{cache: "no-store"}}),
      ]);
      if (sumResp.status === 401 || conResp.status === 401) {{
        ConsoleApp.showToast("Session locked — tap to unlock", () => location.reload());
        return;
      }}
      if (sumResp.status === 403 || conResp.status === 403) {{
        ConsoleApp.showToast("Access forbidden (403)");
        return;
      }}
      if (sumResp.status === 429 || conResp.status === 429) {{
        ConsoleApp.showToast("Rate limit reached (429) — please wait a moment");
        return;
      }}
      if (sumResp.ok) this.report = await sumResp.json();
      if (conResp.ok) this.consoleState = await conResp.json();
      this.hydrate();
      this.refreshBriefing(false);
    }} catch {{}}
  }}
  static showToast(msg, onClick) {{
    let el = document.getElementById("os-toast");
    if (!el) {{
      el = document.createElement("div");
      el.id = "os-toast";
      el.style.cssText = "position:fixed;bottom:16px;left:50%;transform:translateX(-50%);z-index:9999;background:#161922;color:#eba12a;border:1px solid #eba12a;padding:10px 16px;font:12px/1.3 monospace;cursor:pointer;box-shadow:0 4px 16px rgba(0,0,0,.6)";
      document.body.appendChild(el);
    }}
    el.textContent = msg;
    el.style.display = "block";
    el.onclick = onClick ? () => {{ el.style.display = "none"; onClick(); }} : () => {{ el.style.display = "none"; }};
  }}
}}

const app = new ConsoleApp(INITIAL_REPORT, INITIAL_CONSOLE);
app.hydrate();
app.syncFocus();
if ((INITIAL_CONSOLE.watchlist || []).some(w => !w.price_cents)) {{
  fetch("/console/watchlist/refresh", {{method: "POST"}})
    .then(r => r.ok ? r.json() : null)
    .then(d => {{ if (d && d.ok && d.state) {{ app.consoleState = d.state; app.hydrate(); }} }})
    .catch(() => {{}});
}}
setInterval(() => {{
  app.refresh();
  app.syncFocus();
}}, 20000);
</script>
</body>
</html>"""


def render_hub_html(initial_report, console_state=None, default_page="home"):
    """Render the self-contained YM // Console OS interface."""
    if console_state is None:
        goals = fit_analytics.FitGoals().to_dict()
        console_state = {
            "pages": [p.to_dict() for p in console_store.DEFAULT_PAGES],
            "tiles": [t.to_dict() for t in console_store.DEFAULT_TILES],
            "fit_logs": [],
            "fit_goals": goals,
            "fit_summary": fit_analytics.FitAnalytics.compute_summary([], goals),
            "categories": list(console_store.VALID_CATEGORIES),
            "statuses": list(console_store.VALID_STATUSES),
            "writable": False,
        }
    return ConsoleHtmlBuilder().build(initial_report, console_state, default_page=default_page).encode("utf-8")
