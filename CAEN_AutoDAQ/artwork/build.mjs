// Offline, original vector artwork. Run from CAEN_AutoDAQ. Never loaded by the service.
import fs from "node:fs";
import { execFileSync } from "node:child_process";
import os from "node:os";
import path from "node:path";
const base = "python/labflow/",
  tmp = fs.mkdtempSync(path.join(os.tmpdir(), "labflow-art-"));
const steel = "#c8d1d7",
  ink = "#162635",
  light = "#e8edf0",
  white = "#ffffff",
  muted = "#556576",
  lcd = "#0b1925",
  red = "#c72e39",
  navy = "#182e4e",
  yellow = "#f8c43b",
  blue = "#1686b0";
const paint = (n) => "url(#" + n + ")";
const colors = {
  metal: ["#586574", "#d6dfe5", "#fff", "#acb9c4", "#435361"],
  case: ["#899ba8", "#f1f4f5", "#e4eaee", "#c1cdd5"],
  black: ["#526070", "#1d2832", "#101820", "#354354"],
  red: ["#e74a48", "#d6343d", "#ae1929"],
  gold: ["#815624", "#f9d76c", "#fff9c8", "#dcab36", "#94651b"],
  glass: ["#182e40", "#0a1621", "#101e29"],
  dial: ["#e7edf0", "#788694", "#1c2836"],
};
let out, W, H, m, p;
function add(v) {
  out.push(v);
}
function start(model, w, h) {
  m = model;
  W = w;
  H = h;
  out = [];
  p = {
    format: "labflow.panel.v1",
    instrument: m.id,
    side: "front",
    file: "front.png",
    points: {},
    displays: [],
    max_age_s: 30,
    sources: m.sources?.length
      ? m.sources.slice()
      : ["LabFlow logical port diagram"],
  };
  if (m.id === "dt5740") p.sources = ["https://caen.it/products/dt5740/"];
  if (m.id === "scope")
    p.sources.push(
      "https://download.tek.com/manual/MDO3000-Oscilloscope-User-Manual.pdf#page=32",
    );
  if (m.id === "generator")
    p.sources.push(
      "https://www.tek.com/en/products/signal-generators/arbitrary-function-generator/afg31000",
    );
  if (m.id === "dg1000z")
    p.sources.push(
      "https://www.rigol.com/dam/global/downloads/brochures/en/quick-guide/waveform-generators/DG1000Z_QuickGuide_CN-EN.pdf",
    );
  if (m.id === "ds1000z")
    p.sources.push(
      "https://www.rigol.com/dam/global/downloads/brochures/en/user-manual/oscillosopes/DS1000Z_UserGuide_EN.pdf",
    );
  if (m.id === "infiniivision3000t")
    p.sources.push(
      "https://www.keysight.com/eg/en/assets/9018-04184/service-manuals/9018-04184.pdf",
    );
  add(
    '<svg xmlns="http://www.w3.org/2000/svg" width="' +
      w * 2 +
      '" height="' +
      h * 2 +
      '" viewBox="0 0 ' +
      w +
      " " +
      h +
      '"><defs>',
  );
  for (const [n, cs] of Object.entries(colors)) {
    let tag = n === "dial" ? "radialGradient" : "linearGradient";
    add(
      "<" +
        tag +
        ' id="' +
        n +
        '" ' +
        (n === "dial"
          ? 'cx="30%" cy="18%" r="80%"'
          : 'x1="0" y1="0" x2="0.3" y2="1"') +
        ">" +
        cs
          .map(
            (v, i) =>
              '<stop offset="' +
              i / (cs.length - 1) +
              '" stop-color="' +
              v +
              '"/>',
          )
          .join("") +
        "</" +
        tag +
        ">",
    );
  }
  add('</defs><g font-family="DejaVu Sans" text-anchor="middle">');
}
function xy(x, y) {
  return [+(x / W).toFixed(7), +(y / H).toFixed(7)];
}
function pin(name, x, y) {
  if (name in p.points) throw Error(name);
  p.points[name] = xy(x, y);
}
function meter(x, y, w, h, field, opt = {}) {
  p.displays.push({
    source: "settings",
    field,
    rect: [...xy(x, y), ...xy(w, h)],
    ...opt,
  });
}
function box(x, y, w, h, fill, r = 0, stroke = "none", sw = 1) {
  add(
    '<rect x="' +
      x +
      '" y="' +
      y +
      '" width="' +
      w +
      '" height="' +
      h +
      '" rx="' +
      r +
      '" fill="' +
      fill +
      '" stroke="' +
      stroke +
      '" stroke-width="' +
      sw +
      '"/>',
  );
}
function dot(x, y, r, fill, stroke = "none", sw = 1) {
  add(
    '<circle cx="' +
      x +
      '" cy="' +
      y +
      '" r="' +
      r +
      '" fill="' +
      fill +
      '" stroke="' +
      stroke +
      '" stroke-width="' +
      sw +
      '"/>',
  );
}
function line(x, y, X, Y, fill, sw = 1) {
  add(
    '<path d="M' +
      x +
      " " +
      y +
      "L" +
      X +
      " " +
      Y +
      '" stroke="' +
      fill +
      '" stroke-width="' +
      sw +
      '"/>',
  );
}
function label(x, y, text, size = 20, fill = ink, weight = 700) {
  add(
    '<text x="' +
      x +
      '" y="' +
      y +
      '" fill="' +
      fill +
      '" font-weight="' +
      weight +
      '" font-size="' +
      size +
      '">' +
      text +
      "</text>",
  );
}
function screw(x, y, r = 11) {
  dot(x, y, r, paint("metal"), muted);
  line(x - r * 0.6, y + r * 0.45, x + r * 0.6, y - r * 0.45, ink, 3);
}
function knob(x, y, r = 30) {
  dot(x + 1, y + 3, r + 3, ink);
  dot(x, y, r, paint("dial"), muted);
  for (let a = 0; a < 360; a += 12)
    add(
      '<path transform="rotate(' +
        a +
        " " +
        x +
        " " +
        y +
        ')" d="M' +
        x +
        " " +
        (y - r + 1) +
        "v" +
        r * 0.18 +
        '" stroke="#192630" stroke-width="2"/>',
    );
  dot(x, y, r * 0.73, paint("case"), ink, 1.8);
  line(x, y - r * 0.63, x, y - r * 0.3, ink, 3);
}
function led(x, y) {
  dot(x, y, 7, "#41494d", "#848e91", 2);
  dot(x - 2, y - 2, 2, "#98a4ad");
}
function jack(x, y, r = 32, gold = false) {
  dot(x, y + 3, r + 2, "#25303b");
  box(x - r - 3, y - r * 0.16, r * 2 + 6, r * 0.32, paint("metal"), 2, ink);
  dot(x, y, r, paint(gold ? "gold" : "metal"), ink, 1.6);
  dot(x, y, r * 0.8, ink);
  dot(x, y, r * 0.68, paint(gold ? "gold" : "metal"));
  dot(x, y, r * 0.52, "#f5f1db");
  dot(x, y, r * 0.3, "#805b29");
  dot(x, y, r * 0.18, "#211e20");
}
function header(x, y, w, h, n) {
  box(x, y, w, h, ink, 3, muted, 2);
  for (let i = 0; i < n; i++)
    for (let j of [0, 1])
      dot(
        x + ((i + 0.5) * w) / n,
        y + h * (0.32 + 0.36 * j),
        Math.min(3, (w / n) * 0.26),
        paint("gold"),
      );
}
function lcdBox(x, y, w, h) {
  box(x - 6, y - 6, w + 12, h + 12, paint("black"), 9, ink, 2);
  box(x, y, w, h, paint("glass"), 4, "#081119", 2);
}
function finish() {
  let dir = base + "Panels/" + m.id;
  fs.mkdirSync(dir, { recursive: true });
  if (
    m.ports.length !== Object.keys(p.points).length ||
    m.ports.some((a) => !p.points[a.name])
  )
    throw Error(m.id);
  add("</g></svg>");
  let file = tmp + "/" + m.id + ".svg";
  fs.writeFileSync(file, out.join("\n"));
  execFileSync("gdk-pixbuf-thumbnailer", [
    "-s",
    String(Math.min(1800, Math.max(W, H) * 2)),
    file,
    dir + "/front.png",
  ]);
  fs.writeFileSync(dir + "/front.json", JSON.stringify(p, null, 2) + "\n");
}
function bench(model) {
  start(model, 1000, 650);
  const k = m.id,
    gen = ["generator", "dg1000z"].includes(k),
    tek = ["scope", "generator"].includes(k),
    rig = k.startsWith("d"),
    brand = tek ? "Tektronix" : rig ? "RIGOL" : "KEYSIGHT";
  const accent = tek ? "#136394" : rig ? "#f9c342" : "#da2848";
  box(5, 17, 990, 613, paint("black"), 43);
  box(19, 21, 962, 594, paint("case"), 32, steel, 3);
  box(28, 31, 944, 576, tek ? light : rig ? "#e0e4e4" : "#d0d6db", 25);
  box(14, 71, 20, 497, paint("black"), 7);
  box(966, 71, 20, 497, paint("black"), 7);
  label(143, 74, brand, 32, rig ? ink : accent);
  label(
    430,
    74,
    m.name.replace("Tek ", "").replace("RIGOL ", "").replace("Keysight ", ""),
    26,
  );
  label(801, 72, gen ? "WAVEFORM GENERATOR" : "OSCILLOSCOPE", 19);
  lcdBox(64, 106, 535, 331);
  for (let i = 0; i < 6; i++)
    box(617, 114 + 55 * i, 38, 28, paint("metal"), 7, muted);
  for (let i = 0; i < 6; i++)
    box(85 + i * 82, 452, 54, 22, paint("metal"), 6, muted);
  for (let i = 0; i < 3; i++)
    box(688 + 90 * i, 99, 73, 28, i === 2 ? "#abb6af" : steel, 7, muted);
  if (!gen) {
    for (let i = 0; i < 11; i++)
      line(87 + i * 49, 137, 87 + i * 49, 315, "#344853", 1.5);
    for (let i = 0; i < 7; i++)
      line(87, 137 + 29 * i, 577, 137 + 29 * i, "#344853", 1.5);
    label(329, 130, "CAPTURE   /   FIRST WINDOW", 16, "#a1bac9");
    p.waveform = { rect: [...xy(88, 140), ...xy(488, 170)] };
    const keys =
      k === "scope"
        ? ["TRIG:A:MODE", "HOR:RECO"]
        : k === "ds1000z"
          ? [":TRIG:STAT", ":WAV:SOUR"]
          : [":WAV:FORM", ":WAV:SOUR"];
    const names =
      k === "scope"
        ? ["TRIGGER", "RECORD"]
        : k === "ds1000z"
          ? ["TRIGGER", "SOURCE"]
          : ["FORMAT", "SOURCE"];
    for (let i of [0, 1]) {
      let x = 80 + i * 252;
      label(x + 122, 346, names[i], 19, "#a6bccc");
      meter(x, 355, 244, 69, keys[i], { mode: "text" });
    }
    for (let i = 0; i < 3; i++) {
      let x = 723 + i * 91;
      label(x, 162, ["TIME", "LEVEL", "SCALE"][i], 16);
      knob(x, 211, 31);
      for (let j = 0; j < 3; j++)
        box(x - 26, 264 + j * 36, 52, 23, j === 0 ? accent : steel, 5, muted);
      knob(x, 407, 31);
    }
    for (let i = 0; i < 4; i++) {
      let x = 305 + 133 * i;
      box(
        x - 48,
        488,
        96,
        28,
        [yellow, "#58c5da", "#ae8ec7", "#83c179"][i],
        5,
        muted,
      );
      label(x, 510, "CH" + (i + 1), 20);
      jack(x, 558, 34);
      pin("CH" + (i + 1), x, 558);
    }
    jack(892, 553, 27);
    label(892, 508, "AUX", 17);
  } else {
    for (let i = 0; i < 2; i++) {
      let y = 124 + i * 153;
      box(84, y, 492, 132, "#172d3f", 6, "#426076");
      label(137, y + 37, "CH" + (i + 1), 24, i ? "#72c6ef" : yellow);
      label(346, y + 36, "LEVEL", 17, "#a8c1d3");
      label(230, y + 36, tek ? "FREQUENCY" : "FUNCTION", 17, "#a8c1d3");
      label(508, y + 36, "OUTPUT", 17, "#a8c1d3");
      meter(
        288,
        y + 51,
        141,
        65,
        (tek ? "" : ":") + "SOUR" + (i + 1) + ":VOLT",
        { mode: "text" },
      );
      meter(
        93,
        y + 51,
        187,
        65,
        tek ? "SOUR" + (i + 1) + ":FREQ" : ":SOUR" + (i + 1) + ":FUNC",
        tek ? { unit: "Hz" } : { mode: "text" },
      );
      meter(
        437,
        y + 51,
        132,
        65,
        tek ? "OUTP" + (i + 1) + ":STAT" : ":OUTP" + (i + 1),
        { mode: "flag" },
      );
    }
    knob(888, 206, 52);
    for (let i = 0; i < 3; i++)
      for (let j = 0; j < 4; j++) {
        box(683 + i * 49, 155 + j * 37, 39, 28, white, 4, muted);
        label(703 + i * 49, 175, "789456123.0±"[i + 3 * j], 18);
      }
    for (let i = 0; i < 4; i++)
      for (let j = 0; j < 3; j++)
        box(
          688 + i * 65,
          326 + j * 43,
          53,
          28,
          j === 0 ? accent : steel,
          6,
          muted,
        );
    for (let i = 0; i < 2; i++) {
      let x = 715 + 173 * i;
      box(x - 49, 476, 98, 28, i ? "#7abbe1" : yellow, 6, muted);
      label(x, 498, "CH" + (i + 1), 20);
      jack(x, 554, 38);
      pin("CH" + (i + 1), x, 554);
    }
    if (tek) {
      jack(463, 555, 31);
      label(463, 507, "TRIG OUT", 21);
      pin("TRIG OUT", 463, 555);
    }
  }
  dot(96, 550, 25, paint("black"));
  label(96, 559, "⏻", 23, white);
  box(149, 536, 74, 27, ink, 2);
  box(155, 542, 62, 10, steel);
  finish();
}
function high(model) {
  start(model, 720, 1170);
  label(136, 36, "FRONT", 23, muted);
  label(409, 36, "REAR", 23, muted);
  for (let x of [33, 309]) {
    box(x, 58, 203, 1082, paint("red"), 6, ink, 4);
    for (let y of [88, 1106]) screw(x + 101, y, 18);
  }
  box(34, 59, 201, 92, navy, 4);
  label(135, 99, "CAEN", 29, white);
  label(135, 134, m.id.toUpperCase(), 25, white);
  lcdBox(56, 178, 156, 106);
  label(134, 215, "HV", 26, "#cce1ed");
  label(134, 255, "4 CH", 23, "#cce1ed");
  label(134, 323, "ENTER", 17, white);
  knob(134, 379, 37);
  label(134, 452, "SET", 19, white);
  label(611, 138, "V  /  µA", 25, ink);
  for (let i = 0; i < 4; i++) {
    let y = 220 + i * 164;
    label(406, y - 65, "HV " + i, 24, white);
    jack(389, y, 48);
    pin("HV" + i, 389, y);
    header(452, y - 25, 41, 50, 3);
    lcdBox(532, y - 56, 172, 118);
    meter(539, y + 4, 158, 52, "IMON_uA", {
      source: "channel",
      channel: i,
      unit: "µA",
    });
    meter(539, y - 53, 158, 54, "VMON_V", {
      source: "channel",
      channel: i,
      unit: "V",
      polarity: "polarity",
    });
    let t = 476 + i * 84;
    box(46, t, 177, 76, "none", 5, "#f39787", 2);
    label(130, t + 29, "CH" + i, 24, white);
    box(94, t + 42, 73, 23, ink, 4);
    dot(108, t + 54, 12, paint("metal"));
    led(195, t + 27);
    led(195, t + 53);
  }
  label(133, 853, "INTERLOCK", 19, white);
  header(91, 871, 86, 44, 4);
  if (m.ports.some((v) => v.name === "INTERLOCK")) pin("INTERLOCK", 134, 893);
  for (let i = 0; i < 2; i++) box(67 + i * 75, 946, 59, 58, ink, 5, steel, 4);
  box(108, 1019, 54, 48, ink, 5, steel, 4);
  label(133, 1092, "USB", 16, white);
  box(334, 827, 151, 238, paint("metal"), 12, ink, 3);
  box(346, 838, 127, 216, "#1a505b", 9);
  for (let i = 0; i < 3; i++)
    for (let j = 0; j < 7; j++) dot(369 + i * 40, 857 + j * 29, 10, ink, steel);
  label(614, 887, "BDILK", 21, ink);
  lcdBox(535, 906, 161, 70);
  meter(543, 909, 145, 63, "interlock", { mode: "text" });
  label(614, 1013, "ALARM", 21, ink);
  lcdBox(535, 1030, 161, 70);
  meter(543, 1033, 145, 63, "alarm");
  finish();
}
function digitizer(model) {
  const vx = model.id.startsWith("vx"),
    old = model.id === "dt5740",
    n = model.ports.length - (old ? 1 : 2);
  start(model, 1000, 1330);
  let faceX = vx ? 247 : 0;
  if (vx) {
    box(21, 16, 201, 1259, paint("red"), 5, navy, 4);
    box(22, 17, 199, 95, navy);
    label(122, 60, "CAEN", 30, white);
    label(122, 93, m.id.toUpperCase(), 23, white);
    box(55, 130, 92, 76, ink, 6, steel, 6);
    for (let i = 0; i < 2; i++) box(58, 240 + 75 * i, 57, 55, ink, 3, muted, 4);
    for (let i = 0; i < 5; i++) {
      jack(82, 427 + i * 82, 29);
      led(171, 427 + i * 82);
    }
    for (let i = 0; i < 6; i++) led(65 + i * 23, 830);
    for (let i = 0; i < 2; i++) header(49, 890 + i * 159, 145, 107, 10);
    screw(120, 1237, 17);
  } else {
    box(16, 22, 966, 335, paint("black"), 46, ink, 4);
    box(42, 50, 915, 276, paint("red"), 22, ink, 5);
    label(147, 103, "CAEN", 44, white);
    label(744, 103, m.id.toUpperCase(), 38, white);
    line(81, 126, 916, 126, white, 2);
    if (old) {
      for (let j = 0; j < 16; j++) jack(106 + j * 52, 164, 15, true);
      header(400, 197, 384, 35, 34);
    } else if (n === 32) {
      for (let i = 0; i < 32; i++)
        jack(298 + (i % 16) * 38, 157 + Math.floor(i / 16) * 43, 12, true);
    } else for (let i = 0; i < 4; i++) header(270 + i * 162, 154, 150, 54, 20);
    for (let x of [102, 829]) box(x, 241, 66, 51, ink, 6, steel, 4);
    for (let i = 0; i < 6; i++) led(548 + i * 28, 268);
    for (let x of [75, 923]) for (let y of [78, 300]) screw(x, y, 10);
    jack(332, 268, 24);
    if (!old) jack(456, 268, 24);
  }
  let tx = vx ? 82 : 332,
    ty = vx ? 427 : 268;
  pin("TRG IN", tx, ty);
  label(vx ? 164 : 332, vx ? 435 : 313, "TRG IN", vx ? 16 : 19, white);
  if (!old) {
    pin("CLK IN", vx ? 82 : 456, vx ? 509 : 268);
    label(vx ? 164 : 456, vx ? 517 : 313, "CLK IN", vx ? 16 : 19, white);
  }
  let x = faceX + 22,
    y = vx ? 42 : 397,
    w = 956 - faceX;
  if (vx) {
    label(613, 99, m.id.toUpperCase(), 55, ink);
    label(613, 148, "DIGITIZER   /   VME", 22, muted);
    y = 193;
  }
  lcdBox(x, y, w, 126);
  let cells = old
    ? [
        ["STAGE", "stage", "text"],
        ["EVENTS", "events", "number"],
        ["MEAN / s", "mean_rate", "number"],
      ]
    : [
        ["LENGTH", "RecordLengthS", "number"],
        ["ENABLED", "enabled", "count"],
        ["EVENTS", "events", "number"],
      ];
  cells.forEach(([title, field, mode], i) => {
    let left = x + (w * i) / 3;
    label(left + w / 6, y + 36, title, 24, "#b6c9d3");
    meter(left + 6, y + 45, w / 3 - 12, 70, field, {
      source: old ? "acquisition" : i === 2 ? "capture" : "settings",
      mode,
    });
  });
  const top = vx ? 390 : 590;
  box(x, top, w, 1282 - top, "#e4ebef", 18, "#acbac5", 3);
  label(x + w / 2, top + 46, "CHANNEL MAP   /   " + n + " INPUTS", 28, ink);
  const rows = n / 8,
    dx = (w - 30) / 8,
    dy = (1280 - top - 80) / rows;
  for (let i = 0; i < n; i++) {
    let a = x + 15 + dx * ((i % 8) + 0.5),
      b = top + 73 + dy * (Math.floor(i / 8) + 0.5);
    box(
      a - dx * 0.43,
      b - dy * 0.44,
      dx * 0.86,
      dy * 0.88,
      i % 16 < 8 ? white : "#f3f8fb",
      10,
      "#b5c7d0",
      2,
    );
    dot(a, b, 25, ink);
    dot(a, b, 21, paint("metal"));
    dot(a, b, 16, "#27394a");
    label(a, b + 8, i, 23, white);
    pin("CH" + i, a, b);
  }
  label(505, 1318, "LOGICAL CHANNELS    •    NOT A PINOUT", 22, muted);
  finish();
}
function logic(model) {
  start(model, 660, 1170);
  box(26, 13, 608, 1139, paint("red"), 12, navy, 5);
  box(27, 14, 606, 109, navy);
  label(147, 79, "CAEN", 43, white);
  label(471, 78, "N1081B", 39, white);
  lcdBox(100, 158, 460, 174);
  label(331, 202, "LOGIC   /   SECTIONS READ", 22, light);
  meter(231, 211, 198, 102, "sections", { mode: "count" });
  for (let i of [0, 1, 2, 3]) {
    let a = "ABCD"[i],
      y = 393 + i * 179;
    box(52, y, 556, 168, "none", 11, "#ffd2bf", 2);
    box(58, y + 6, 50, 156, navy, 7);
    label(83, y + 95, a, 27, white);
    line(383, y + 3, 383, y + 165, light, 2);
    for (let j = 0; j < 10; j++) {
      let input = j < 6,
        idx = input ? j : j - 6,
        x = input ? 166 + (idx % 3) * 83 : 452 + (idx % 2) * 94,
        b = y + 47 + Math.floor(idx / (input ? 3 : 2)) * 78;
      jack(x, b, 26, true);
      pin(a + (input ? " IN" : " OUT") + (idx + 1), x, b);
      label(x + 31, b - 25, idx + 1, 16, white);
    }
    led(580, y + 44);
    led(580, y + 123);
  }
  label(252, 382, "IN", 24, white);
  label(490, 382, "OUT", 24, white);
  for (let x of [61, 599]) for (let y of [150, 1129]) screw(x, y);
  finish();
}
function preamp(model) {
  start(model, 930, 1120);
  box(26, 26, 878, 397, paint("case"), 15, ink, 4);
  box(32, 32, 866, 100, navy, 8);
  label(176, 97, "mesytec", 46, white);
  label(758, 95, "MPR-16", 42, white);
  for (let x of [55, 875]) for (let y of [152, 390]) screw(x, y);
  header(103, 174, 309, 66, 17);
  label(256, 271, "IDC 34", 22);
  header(512, 174, 298, 66, 13);
  label(661, 271, "DB 25", 22);
  ["BIAS", "GUARD", "PULSER", "LV", "RANGE"].forEach((key, i) => {
    let x = 148 + 158 * i;
    jack(x, 333, 28);
    pin(key, x, 333);
    label(x, 397, key, 21);
  });
  label(466, 474, "LOGICAL CHANNEL MAP   /   NOT A PINOUT", 26, muted);
  for (let j of [0, 1]) {
    let y = 500 + j * 293;
    box(29, y, 872, 275, "#e3e9ec", 14, steel, 4);
    label(464, y + 41, j ? "OUTPUTS    /    DIFFERENTIAL" : "INPUTS", 24, navy);
    for (let i = 0; i < 16; i++) {
      let x = 104 + (i % 8) * 103,
        b = y + 105 + Math.floor(i / 8) * 105;
      dot(x, b, 38, paint("metal"), muted);
      dot(x, b, 32, ink);
      label(x, b + 9, i + 1, 26, white);
      pin((j ? "OUT" : "IN") + (i + 1), x, b);
    }
  }
  finish();
}
function generic(model) {
  start(model, 840, 433);
  box(12, 19, 816, 392, paint("black"), 24, ink, 4);
  box(28, 33, 784, 360, paint("case"), 14, ink, 3);
  box(29, 43, 782, 79, navy, 6);
  label(
    420,
    94,
    {
      amp: "AMPLIFIER",
      csa: "CHARGE PREAMP",
      detector: "DETECTOR",
      splitter: "ACTIVE SPLITTER",
      supply: "HV SUPPLY",
    }[m.id],
    31,
    white,
  );
  for (let x of [60, 780]) for (let y of [153, 356]) screw(x, y, 12);
  m.ports.forEach((a, i) => {
    let x = 420 + (i - (m.ports.length - 1) / 2) * 243;
    jack(x, 228, 64);
    label(x, 335, a.name, 31);
    pin(a.name, x, 228);
  });
  label(420, 377, "GENERIC    /    PORT MAP", 18, muted);
  finish();
}
for (const f of fs
  .readdirSync(base + "Instruments")
  .filter((s) => s.endsWith(".instrument.json"))) {
  const model = JSON.parse(fs.readFileSync(base + "Instruments/" + f));
  if (model.id === "mhv4") {
    execFileSync("gdk-pixbuf-thumbnailer", [
      "-s",
      "1620",
      "artwork/mhv4.svg",
      base + "Panels/mhv4/front.png",
    ]);
    continue;
  }
  const render = model.n14xx
    ? high
    : model.id === "n1081b"
      ? logic
      : model.id === "mpr16"
        ? preamp
        : model.interface === "caen_dig2" || model.id === "dt5740"
          ? digitizer
          : model.driver === "visa_bench"
            ? bench
            : generic;
  render(model);
}
console.log("Vector sources: " + tmp);
