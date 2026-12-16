import fs from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import ts from "typescript";

const FRONTEND_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const STUBS_DIR = path.join(FRONTEND_ROOT, "test", "stubs");

const EXACT_STUBS = new Map([
  ["next/navigation", path.join(STUBS_DIR, "next-navigation.mjs")],
  ["next/link", path.join(STUBS_DIR, "next-link.mjs")],
  ["sonner", path.join(STUBS_DIR, "sonner.mjs")],
  ["@/lib/i18n", path.join(STUBS_DIR, "i18n.mjs")],
  ["@/lib/session", path.join(STUBS_DIR, "session.mjs")],
]);

const EXTENSIONS = [".ts", ".tsx", ".mjs", ".js"];

function resolveFile(basePath) {
  if (fs.existsSync(basePath) && fs.statSync(basePath).isFile()) {
    return basePath;
  }
  for (const ext of EXTENSIONS) {
    const candidate = basePath + ext;
    if (fs.existsSync(candidate) && fs.statSync(candidate).isFile()) {
      return candidate;
    }
  }
  for (const ext of EXTENSIONS) {
    const candidate = path.join(basePath, "index" + ext);
    if (fs.existsSync(candidate) && fs.statSync(candidate).isFile()) {
      return candidate;
    }
  }
  return null;
}

export async function resolve(specifier, context, nextResolve) {
  const stub = EXACT_STUBS.get(specifier);
  if (stub) {
    return { url: pathToFileURL(stub).href, shortCircuit: true };
  }

  if (specifier.startsWith("@/")) {
    const target = resolveFile(path.join(FRONTEND_ROOT, specifier.slice(2)));
    if (target) {
      return { url: pathToFileURL(target).href, shortCircuit: true };
    }
  }

  if ((specifier.startsWith("./") || specifier.startsWith("../")) && context.parentURL?.startsWith("file:")) {
    const parentDir = path.dirname(fileURLToPath(context.parentURL));
    const target = resolveFile(path.resolve(parentDir, specifier));
    if (target) {
      return { url: pathToFileURL(target).href, shortCircuit: true };
    }
  }

  return nextResolve(specifier, context);
}

export async function load(url, context, nextLoad) {
  if (url.startsWith("file:") && (url.endsWith(".ts") || url.endsWith(".tsx"))) {
    const filePath = fileURLToPath(url);
    const source = fs.readFileSync(filePath, "utf8");
    const { outputText } = ts.transpileModule(source, {
      fileName: filePath,
      compilerOptions: {
        target: ts.ScriptTarget.ES2022,
        module: ts.ModuleKind.ESNext,
        jsx: ts.JsxEmit.ReactJSX,
        esModuleInterop: true,
        isolatedModules: true,
      },
    });
    return { format: "module", source: outputText, shortCircuit: true };
  }
  return nextLoad(url, context);
}
