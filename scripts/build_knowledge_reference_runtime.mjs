import { createHash } from "node:crypto";
import { execFileSync } from "node:child_process";
import { readFile, readdir, writeFile, mkdir } from "node:fs/promises";
import { createRequire } from "node:module";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const PROJECT_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const SOURCE_PATHS = [
  "package.json",
  "pnpm-lock.yaml",
  "pnpm-workspace.yaml",
  "packages/core/package.json",
  "packages/core/src/types/index.ts",
  "packages/core/src/retrieval/retrieval.ts",
  "packages/core/src/status/status.ts",
  "packages/cli/package.json",
  "packages/cli/src/index.ts",
  "packages/mcp/package.json",
  "packages/mcp/src/tools/knowledge-search.ts",
  "packages/mcp/src/tools/knowledge-status.ts",
  "packages/skill/package.json",
  "packages/skill/src/index.ts",
];
const CONTRACT_NAMES = [
  "SourceSpec",
  "ContentType",
  "RetrievalStrategy",
  "EntryLayer",
  "ExecutionMode",
  "SearchInput",
  "RetrievalMeta",
  "QuestionType",
  "RetrievalPlan",
  "DomainDecision",
  "PlanHints",
  "RetrievalResult",
  "RetrievalCandidate",
  "RetrievalEvidence",
  "KnowledgeStatus",
];

function parseArgs(argv) {
  const values = {};
  for (let index = 0; index < argv.length; index += 2) {
    const key = argv[index];
    const value = argv[index + 1];
    if (!key?.startsWith("--") || value == null) {
      throw new Error(`Invalid argument near ${key ?? "<end>"}`);
    }
    values[key.slice(2)] = value;
  }
  for (const required of [
    "source-root",
    "source-git-repo",
    "output-dir",
    "commit",
    "tree",
    "tracked-count",
  ]) {
    if (!values[required]) throw new Error(`Missing --${required}`);
  }
  return values;
}

function sha256(content) {
  return createHash("sha256").update(content).digest("hex");
}

function stable(value) {
  if (Array.isArray(value)) return value.map(stable);
  if (value && typeof value === "object") {
    return Object.fromEntries(
      Object.entries(value)
        .sort(([left], [right]) => left.localeCompare(right))
        .map(([key, item]) => [key, stable(item)]),
    );
  }
  return value;
}

function stripUndefinedUnion(ts, type, checker) {
  if (!type.isUnion()) return type;
  const remaining = type.types.filter(
    (item) => (item.flags & ts.TypeFlags.Undefined) === 0,
  );
  return remaining.length === 1 ? remaining[0] : checker.getUnionType(remaining);
}

function serializeType(ts, checker, type, location, stack = new Set()) {
  type = stripUndefinedUnion(ts, type, checker);
  if (type.isUnion()) {
    const stringValues = type.types
      .filter((item) => item.isStringLiteral())
      .map((item) => item.value);
    if (stringValues.length === type.types.length) {
      return { kind: "string", enum: stringValues.sort() };
    }
    return {
      kind: "union",
      anyOf: type.types.map((item) => serializeType(ts, checker, item, location, stack)),
    };
  }
  if (type.isStringLiteral()) return { kind: "string", const: type.value };
  if (type.isNumberLiteral()) return { kind: "number", const: type.value };
  if (type.flags & ts.TypeFlags.StringLike) return { kind: "string" };
  if (type.flags & ts.TypeFlags.NumberLike) return { kind: "number" };
  if (type.flags & ts.TypeFlags.BooleanLike) return { kind: "boolean" };
  if (type.flags & ts.TypeFlags.Null) return { kind: "null" };
  if (type.flags & ts.TypeFlags.Undefined) return { kind: "undefined" };
  if (checker.isArrayType(type) || checker.isTupleType(type)) {
    const item = checker.getIndexTypeOfType(type, ts.IndexKind.Number);
    return {
      kind: "array",
      items: item ? serializeType(ts, checker, item, location, stack) : { kind: "unknown" },
    };
  }

  const identity = checker.typeToString(type, location, ts.TypeFormatFlags.NoTruncation);
  if (stack.has(identity)) return { kind: "reference", name: identity };
  const properties = checker.getPropertiesOfType(type);
  if (properties.length > 0) {
    const nextStack = new Set(stack).add(identity);
    const serialized = {};
    const required = [];
    for (const property of properties) {
      const declaration = property.valueDeclaration ?? property.declarations?.[0] ?? location;
      const propertyType = checker.getTypeOfSymbolAtLocation(property, declaration);
      serialized[property.name] = serializeType(
        ts,
        checker,
        propertyType,
        declaration,
        nextStack,
      );
      if ((property.flags & ts.SymbolFlags.Optional) === 0) required.push(property.name);
    }
    return {
      kind: "object",
      properties: serialized,
      required: required.sort(),
    };
  }
  return { kind: "unknown", typeText: identity };
}

async function extractContracts(ts, typesPath, typesSource, commit) {
  const options = {
    strict: true,
    target: ts.ScriptTarget.ES2022,
    module: ts.ModuleKind.NodeNext,
    moduleResolution: ts.ModuleResolutionKind.NodeNext,
    skipLibCheck: true,
  };
  const host = ts.createCompilerHost(options);
  const originalGetSourceFile = host.getSourceFile.bind(host);
  host.getSourceFile = (fileName, languageVersion, onError, shouldCreateNewSourceFile) => {
    if (resolve(fileName) === resolve(typesPath)) {
      return ts.createSourceFile(fileName, typesSource, languageVersion, true);
    }
    return originalGetSourceFile(
      fileName,
      languageVersion,
      onError,
      shouldCreateNewSourceFile,
    );
  };
  const program = ts.createProgram([typesPath], options, host);
  const diagnostics = ts.getPreEmitDiagnostics(program);
  if (diagnostics.length > 0) {
    const message = ts.formatDiagnosticsWithColorAndContext(diagnostics, {
      getCanonicalFileName: (path) => path,
      getCurrentDirectory: () => process.cwd(),
      getNewLine: () => "\n",
    });
    throw new Error(message);
  }
  const checker = program.getTypeChecker();
  const source = program.getSourceFile(typesPath);
  if (!source) throw new Error("TypeScript contract source was not loaded");
  const declarations = {};
  const schemas = {};
  for (const statement of source.statements) {
    const name = statement.name?.text;
    if (!name || !CONTRACT_NAMES.includes(name)) continue;
    const symbol = checker.getSymbolAtLocation(statement.name);
    if (!symbol) throw new Error(`Missing type symbol for ${name}`);
    declarations[name] = statement.getText(source);
    schemas[name] = serializeType(
      ts,
      checker,
      checker.getDeclaredTypeOfSymbol(symbol),
      statement,
    );
  }
  const missing = CONTRACT_NAMES.filter((name) => !schemas[name]);
  if (missing.length > 0) throw new Error(`Missing contracts: ${missing.join(", ")}`);
  return stable({
    schemaVersion: "knowledge-reference-contracts.v2",
    sourceCommit: commit,
    generatedBy: "typescript-compiler-api",
    compilerVersion: ts.version,
    declarations,
    types: schemas,
  });
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  const sourceRoot = resolve(args["source-root"]);
  const sourceGitRepo = resolve(args["source-git-repo"]);
  const outputDir = resolve(args["output-dir"]);
  const requireFromSource = createRequire(
    join(sourceRoot, "packages/core/package.json"),
  );
  let esbuild;
  try {
    esbuild = requireFromSource("esbuild");
  } catch (error) {
    if (error?.code !== "MODULE_NOT_FOUND") throw error;
    const pnpmStore = join(sourceRoot, "node_modules/.pnpm");
    const esbuildPackage = (await readdir(pnpmStore)).find((name) =>
      /^esbuild@/.test(name),
    );
    if (!esbuildPackage) throw new Error("Pinned reference install has no esbuild package");
    esbuild = requireFromSource(
      join(pnpmStore, esbuildPackage, "node_modules/esbuild"),
    );
  }
  const ts = requireFromSource("typescript");
  const retrievalPath = join(sourceRoot, "packages/core/src/retrieval/retrieval.ts");
  const statusPath = join(sourceRoot, "packages/core/src/status/status.ts");
  const typesPath = join(sourceRoot, "packages/core/src/types/index.ts");
  const harnessPath = join(PROJECT_ROOT, "tests/knowledge_reference/reference_harness.ts");
  const gitSource = (path) =>
    execFileSync("git", ["-C", sourceGitRepo, "show", `${args.commit}:${path}`], {
      maxBuffer: 16 * 1024 * 1024,
    });
  const retrievalSource = gitSource("packages/core/src/retrieval/retrieval.ts");
  const statusSource = gitSource("packages/core/src/status/status.ts");
  const typesSource = gitSource("packages/core/src/types/index.ts");
  await mkdir(outputDir, { recursive: true });

  const runtimePath = join(outputDir, "reference-runtime.mjs");
  await esbuild.build({
    entryPoints: [harnessPath],
    outfile: runtimePath,
    bundle: true,
    format: "esm",
    platform: "node",
    target: "node22",
    sourcemap: "external",
    sourcesContent: true,
    legalComments: "none",
    define: {
      __REFERENCE_COMMIT__: JSON.stringify(args.commit),
    },
    plugins: [
      {
        name: "pinned-reference-aliases",
        setup(build) {
          build.onResolve({ filter: /^@reference\/retrieval$/ }, () => ({ path: retrievalPath }));
          build.onResolve({ filter: /^@reference\/status$/ }, () => ({ path: statusPath }));
          build.onLoad({ filter: /retrieval[\\/]retrieval\.ts$/ }, (item) =>
            resolve(item.path) === resolve(retrievalPath)
              ? { contents: retrievalSource, loader: "ts" }
              : null,
          );
          build.onLoad({ filter: /status[\\/]status\.ts$/ }, (item) =>
            resolve(item.path) === resolve(statusPath)
              ? { contents: statusSource, loader: "ts" }
              : null,
          );
          build.onResolve({ filter: /embedding[\\/]embedder\.js$/ }, () => ({
            path: "reference-embedder-stub",
            namespace: "reference-stub",
          }));
          build.onLoad(
            { filter: /.*/, namespace: "reference-stub" },
            () => ({
              contents: "export async function createEmbedder() { throw new Error('synthetic runtime disables embeddings'); }",
              loader: "js",
            }),
          );
        },
      },
    ],
  });

  const mapPath = `${runtimePath}.map`;
  const sourceMap = JSON.parse(await readFile(mapPath, "utf8"));
  sourceMap.sources = sourceMap.sources.map((source) => {
    if (source.endsWith("packages/core/src/retrieval/retrieval.ts")) {
      return `knowledge_research@${args.commit}/packages/core/src/retrieval/retrieval.ts`;
    }
    if (source.endsWith("packages/core/src/status/status.ts")) {
      return `knowledge_research@${args.commit}/packages/core/src/status/status.ts`;
    }
    if (source.endsWith("reference_harness.ts")) {
      return "project/tests/knowledge_reference/reference_harness.ts";
    }
    if (source.includes("reference-embedder-stub")) return "synthetic/reference-embedder-stub.js";
    return source.replaceAll("\\", "/");
  });
  await writeFile(mapPath, `${JSON.stringify(sourceMap)}\n`, "utf8");

  const contractSchema = await extractContracts(
    ts,
    typesPath,
    typesSource.toString("utf8"),
    args.commit,
  );
  await writeFile(
    join(outputDir, "contract-schema.json"),
    `${JSON.stringify(contractSchema, null, 2)}\n`,
    "utf8",
  );

  const sourceHashes = {};
  const aggregate = createHash("sha256");
  for (const path of [...SOURCE_PATHS].sort()) {
    const content = gitSource(path);
    sourceHashes[path] = sha256(content);
    aggregate.update(path);
    aggregate.update("\0");
    aggregate.update(content);
    aggregate.update("\0");
  }
  const rootPackage = JSON.parse(gitSource("package.json").toString("utf8"));
  const packagePaths = SOURCE_PATHS.filter(
    (path) => path === "package.json" || /^packages\/[^/]+\/package\.json$/.test(path),
  ).sort();
  const packages = [];
  for (const path of packagePaths) {
    const item = JSON.parse(gitSource(path).toString("utf8"));
    packages.push({
      name: item.name,
      path,
      private: item.private ?? false,
      scripts: stable(item.scripts ?? {}),
      version: item.version ?? null,
    });
  }
  const runtime = await readFile(runtimePath);
  const runtimeMap = await readFile(mapPath);
  const schema = await readFile(join(outputDir, "contract-schema.json"));
  const harness = await readFile(harnessPath);
  const provenance = stable({
    schemaVersion: "knowledge-reference-provenance.v2",
    source: {
      commit: args.commit,
      tree: args.tree,
      trackedFileCount: Number(args["tracked-count"]),
      readMethod: "git-object-database",
      remoteUrlRecorded: false,
      aggregateSourceSha256: aggregate.digest("hex"),
      sourceHashes,
    },
    toolchain: {
      nodeEngine: rootPackage.engines.node,
      lockfileVersion: "6.0",
      observedNodeVersion: process.version,
      observedPnpmVersion: "11.16.0",
      refreshPnpmVersion: "8.15.9",
      typescriptVersion: ts.version,
      esbuildVersion: esbuild.version,
    },
    packages,
    publicCommands: stable(rootPackage.scripts),
    knownMissingInputs: [
      "fixtures/files",
      "fixtures/regression/mvp-query-suite.json",
      "scripts/eval_regression.py",
    ],
    artifacts: {
      harnessSha256: sha256(harness),
      runtimeSha256: sha256(runtime),
      runtimeSourceMapSha256: sha256(runtimeMap),
      contractSchemaSha256: sha256(schema),
    },
  });
  await writeFile(
    join(outputDir, "provenance.json"),
    `${JSON.stringify(provenance, null, 2)}\n`,
    "utf8",
  );
}

await main();
