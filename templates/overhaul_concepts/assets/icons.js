'use strict';

const icon = (() => {
  const paths = {
    command:'M12 2 2 7l10 5 10-5z M2 12l10 5 10-5 M2 17l10 5 10-5',
    trade:'M3 4v16h18 M6 15l5-6 4 3 6-8m-6 0h6v6',
    fit:'M3 13H1 M3 9C1 4 8 1 12 6c5-6 13-1 9 6l-9 9-5-5 M4 13h3l2-4 3 7 2-5 1 2h4',
    fleet:'M9 3h6v5H9zM3 16h6v5H3zM15 16h6v5h-6zM12 8v4m-6 4v-4h12v4',
    inbox:'M2 13l4-9h12l4 9v7H2zM2 13h6l2 3h4l2-3h6',
    check:'M5 12l4 4L19 6',
    time:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M12 6v6l4 2',
    phone:'M8 2h8q2 0 2 2v16q0 2-2 2H8q-2 0-2-2V4q0-2 2-2z M11 19h2',
    watch:'M2 12Q12-4 22 12 12 28 2 12z M15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0',
    close:'M5 5l14 14M19 5 5 19', add:'M5 12h14M12 5v14', up:'M12 20V4m-7 7 7-7 7 7',
    right:'M4 12h16m-7-7 7 7-7 7', left:'M20 12H4m7-7-7 7 7 7',
    down:'m6 9 6 6 6-6', open:'M5 19 19 5M6 5h13v13',
    archive:'M3 4h18v5H3zM5 9v11h14V9m-9 4h4',
    read:'M3 8l9-6 9 6v12H3zM3 8l9 6 9-6',
    settings:'M3 6h3m4 0h11M3 12h11m4 0h3M3 18h6m4 0h8 M10 6a2 2 0 1 1-4 0 2 2 0 1 1 4 0M18 12a2 2 0 1 1-4 0 2 2 0 1 1 4 0M13 18a2 2 0 1 1-4 0 2 2 0 1 1 4 0',
    grid:'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
    focus:'M3 8V3h5m8 0h5v5M3 16v5h5m8 0h5v-5 M16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0',
    search:'M16 16l5 5 M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 1 1 15 0',
    lock:'M5 10h14v11H5zM8 10V7a4 4 0 1 1 8 0v3M12 14v3',
    signal:'M4 20v-3m5 3v-8m5 8V8m5 12V3',
    sun:'M12 1v3m0 16v3M1 12h3m16 0h3M4 4l2 2m12 12 2 2M4 20l2-2M18 6l2-2 M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0',
    sparkle:'M10 3Q10 12 1 13q9 0 9 9 1-9 10-9-9-1-10-10z M19 2v6m-3-3h6',
    mountain:'M1 20 10 4l5 9 3-5 5 12zM7 10l3 2 2-3',
    pulse:'M1 12h6l3-9 4 18 3-9h6',
    play:'M6 4v16l14-8z', pause:'M8 5v14M16 5v14',
    terminal:'M4 5l7 7-7 7m9 0h8',
    expand:'M14 3h7v7m-7 0 7-7M3 14v7h7m0-7-7 7',
    book:'M12 6Q7 3 2 5v14q5-2 10 1 5-3 10-1V5q-5-2-10 1v14',
    more:'M5 12h.1M12 12h.1M19 12h.1',
    reset:'M3 4v6h6M3 10a9 9 0 1 1 2 8',
    rain:'M6 15a5 5 0 0 1 0-10 7 7 0 0 1 13 3 4 4 0 0 1-1 8M8 16l-2 5m7-5-2 5',
    split:'M2 4h20v16H2zM12 4v16'
  };
  return (id, size=17) => `<svg class="icon" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="${id==='more'?3.8:1.7}" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${paths[id] || paths.command}"/></svg>`;
})();
