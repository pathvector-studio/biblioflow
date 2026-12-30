// Minimal PNG reader/writer for the store assets (no dependencies; node:zlib only).
// Supports what headless Chromium emits: 8-bit, non-interlaced, grayscale/RGB/RGBA.
//
//   node png.mjs flatten <file.png>...   rewrite RGBA files as 24-bit RGB (alpha
//                                        composited over white); CWS screenshots and
//                                        promo tiles must not have an alpha channel.
import { readFileSync, writeFileSync } from "node:fs";
import { inflateSync, deflateSync } from "node:zlib";
import { fileURLToPath } from "node:url";

const SIGNATURE = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
const CHANNELS = { 0: 1, 2: 3, 4: 2, 6: 4 };

export function readChunks(buf) {
  if (!buf.subarray(0, 8).equals(SIGNATURE)) throw new Error("not a PNG");
  const chunks = [];
  for (let off = 8; off < buf.length; ) {
    const len = buf.readUInt32BE(off);
    const type = buf.toString("latin1", off + 4, off + 8);
    chunks.push({ type, data: buf.subarray(off + 8, off + 8 + len) });
    off += 12 + len;
    if (type === "IEND") break;
  }
  return chunks;
}

export function decode(buf) {
  const chunks = readChunks(buf);
  const ihdr = chunks[0].data;
  const info = {
    width: ihdr.readUInt32BE(0),
    height: ihdr.readUInt32BE(4),
    bitDepth: ihdr[8],
    colorType: ihdr[9],
    interlace: ihdr[12],
    chunkTypes: chunks.map((c) => c.type),
  };
  const ch = CHANNELS[info.colorType];
  if (info.bitDepth !== 8 || !ch || info.interlace !== 0) {
    return { ...info, pixels: null }; // header-only; enough for size checks
  }
  const raw = inflateSync(Buffer.concat(chunks.filter((c) => c.type === "IDAT").map((c) => c.data)));
  const stride = info.width * ch;
  const out = Buffer.alloc(stride * info.height);
  for (let y = 0; y < info.height; y++) {
    const filter = raw[y * (stride + 1)];
    const src = raw.subarray(y * (stride + 1) + 1, (y + 1) * (stride + 1));
    const row = y * stride;
    for (let x = 0; x < stride; x++) {
      const a = x >= ch ? out[row + x - ch] : 0;
      const b = y > 0 ? out[row - stride + x] : 0;
      const c = x >= ch && y > 0 ? out[row - stride + x - ch] : 0;
      let v;
      switch (filter) {
        case 0: v = 0; break;
        case 1: v = a; break;
        case 2: v = b; break;
        case 3: v = (a + b) >> 1; break;
        case 4: {
          const p = a + b - c, pa = Math.abs(p - a), pb = Math.abs(p - b), pc = Math.abs(p - c);
          v = pa <= pb && pa <= pc ? a : pb <= pc ? b : c;
          break;
        }
        default: throw new Error(`bad filter ${filter}`);
      }
      out[row + x] = (src[x] + v) & 0xff;
    }
  }
  return { ...info, channels: ch, pixels: out };
}

const CRC_TABLE = Array.from({ length: 256 }, (_, n) => {
  let c = n;
  for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
  return c >>> 0;
});
function crc32(buf) {
  let c = 0xffffffff;
  for (const byte of buf) c = CRC_TABLE[(c ^ byte) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}
function chunk(type, data) {
  const head = Buffer.alloc(8);
  head.writeUInt32BE(data.length, 0);
  head.write(type, 4, "latin1");
  const crc = Buffer.alloc(4);
  crc.writeUInt32BE(crc32(Buffer.concat([head.subarray(4), data])), 0);
  return Buffer.concat([head, data, crc]);
}

// Encode 8-bit RGB pixels. Only IHDR/IDAT/IEND are written (no text/time chunks).
export function encodeRgb(width, height, rgb) {
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(width, 0);
  ihdr.writeUInt32BE(height, 4);
  ihdr[8] = 8; ihdr[9] = 2; // 8-bit truecolor, no alpha
  const stride = width * 3;
  const raw = Buffer.alloc((stride + 1) * height);
  for (let y = 0; y < height; y++) rgb.copy(raw, y * (stride + 1) + 1, y * stride, (y + 1) * stride);
  return Buffer.concat([
    SIGNATURE,
    chunk("IHDR", ihdr),
    chunk("IDAT", deflateSync(raw, { level: 9 })),
    chunk("IEND", Buffer.alloc(0)),
  ]);
}

export function flatten(file) {
  const img = decode(readFileSync(file));
  if (!img.pixels) throw new Error(`${file}: unsupported PNG layout`);
  if (img.colorType === 2) return false;
  const n = img.width * img.height;
  const rgb = Buffer.alloc(n * 3);
  for (let i = 0; i < n; i++) {
    const p = img.pixels.subarray(i * img.channels, (i + 1) * img.channels);
    const gray = img.channels <= 2;
    const alpha = img.channels === 4 ? p[3] : img.channels === 2 ? p[1] : 255;
    for (let k = 0; k < 3; k++) {
      const v = gray ? p[0] : p[k];
      rgb[i * 3 + k] = Math.round((v * alpha + 255 * (255 - alpha)) / 255);
    }
  }
  writeFileSync(file, encodeRgb(img.width, img.height, rgb));
  return true;
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const [cmd, ...files] = process.argv.slice(2);
  if (cmd !== "flatten" || files.length === 0) {
    console.error("usage: node png.mjs flatten <file.png>...");
    process.exit(2);
  }
  for (const f of files) console.log(`${flatten(f) ? "flattened" : "already RGB"}: ${f}`);
}
