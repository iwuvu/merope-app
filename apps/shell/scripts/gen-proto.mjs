// Generate src/rpc/gen.ts from protocol/merope-rpc.schema.json (the single source of truth).
// json-schema-to-typescript only emits reachable definitions and ignores `$defs` for
// --unreachableDefinitions, so we wrap the schema in a root object that references every $def.
import { readFile, writeFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";
import { compile } from "json-schema-to-typescript";

const here = dirname(fileURLToPath(import.meta.url));
const schemaPath = resolve(here, "../../../protocol/merope-rpc.schema.json");
const outPath = resolve(here, "../src/rpc/gen.ts");

const schema = JSON.parse(await readFile(schemaPath, "utf8"));
const defs = schema.$defs ?? {};
const wrapper = {
  title: "MeropeProtocolDefs",
  description: "Every $def of the protocol, keyed by its schema name.",
  type: "object",
  additionalProperties: false,
  $defs: defs,
  properties: Object.fromEntries(Object.keys(defs).map((k) => [k, { $ref: `#/$defs/${k}` }])),
};

const ts = await compile(wrapper, "MeropeProtocolDefs", {
  additionalProperties: false,
  unknownAny: true,
  bannerComment:
    `/* eslint-disable */\n/**\n * GENERATED from protocol/merope-rpc.schema.json (x-protocol-version ${schema["x-protocol-version"]}).\n * Do not edit by hand. Regenerate with: corepack pnpm --filter @merope/shell proto\n */`,
});
const extra = `\nexport const PROTOCOL_VERSION = ${JSON.stringify(schema["x-protocol-version"])};\n`;
await writeFile(outPath, ts + extra);
console.log(`wrote ${outPath} (${Object.keys(defs).length} defs)`);
