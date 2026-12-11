#!/usr/bin/env node
/**
 * Copyright (C) 2023 - 2026 Ben Chapman
 *
 * This program is free software: you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation, either version 3 of the License, or
 * (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with this program.  If not, see <https://www.gnu.org/licenses/>.
 */

// Generates TypeScript wire types in web/src/lib/api/schema.generated.ts
// from the published JSON Schema api/schema/api.schema.json (API-001, API-003, API-004).
// Usage:
//   node scripts/generate-api-types.mjs
//   node scripts/generate-api-types.mjs --check

import { readFileSync, writeFileSync, mkdirSync, existsSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const schemaPath = resolve(root, 'api/schema/api.schema.json');
const outPath = resolve(root, 'web/src/lib/api/schema.generated.ts');

const schema = JSON.parse(readFileSync(schemaPath, 'utf8'));
const defs = schema.$defs ?? {};

/**
 * Convert a JSON Schema fragment into a TypeScript type expression.
 * @param {Record<string, unknown>} node
 * @param {number} indent
 * @returns {string}
 */
function renderType(node, indent = 0) {
	if (!node || typeof node !== 'object') return 'unknown';

	if (typeof node.$ref === 'string') {
		const prefix = '#/$defs/';
		if (!node.$ref.startsWith(prefix)) {
			throw new Error(`Unsupported $ref: ${node.$ref}`);
		}
		return node.$ref.slice(prefix.length);
	}

	if ('const' in node) {
		return JSON.stringify(node.const);
	}

	if (Array.isArray(node.enum)) {
		return node.enum.map((v) => JSON.stringify(v)).join(' | ');
	}

	if (Array.isArray(node.anyOf)) {
		const parts = node.anyOf.map((branch) => renderType(branch, indent));
		return [...new Set(parts)].join(' | ');
	}

	if (Array.isArray(node.oneOf)) {
		const parts = node.oneOf.map((branch) => renderType(branch, indent));
		return [...new Set(parts)].join(' | ');
	}

	switch (node.type) {
		case 'string':
			return 'string';
		case 'number':
		case 'integer':
			return 'number';
		case 'boolean':
			return 'boolean';
		case 'null':
			return 'null';
		case 'array': {
			const inner = renderType(/** @type {Record<string, unknown>} */ (node.items ?? {}), indent);
			return inner.includes(' | ') ? `(${inner})[]` : `${inner}[]`;
		}
		case 'object': {
			const props = /** @type {Record<string, Record<string, unknown>> | undefined} */ (node.properties);
			if (props && Object.keys(props).length > 0) {
				const required = new Set(Array.isArray(node.required) ? node.required : []);
				const pad = '\t'.repeat(indent + 1);
				const closePad = '\t'.repeat(indent);
				const lines = Object.keys(props)
					.sort()
					.map((key) => {
						const opt = required.has(key) ? '' : '?';
						const safeKey = /^[A-Za-z_$][A-Za-z0-9_$]*$/.test(key) ? key : JSON.stringify(key);
						return `${pad}${safeKey}${opt}: ${renderType(props[key], indent + 1)};`;
					});
				return `{\n${lines.join('\n')}\n${closePad}}`;
			}
			if (node.additionalProperties === true) {
				return 'Record<string, unknown>';
			}
			if (node.additionalProperties && typeof node.additionalProperties === 'object') {
				const valType = renderType(/** @type {Record<string, unknown>} */ (node.additionalProperties), indent);
				return `Record<string, ${valType}>`;
			}
			return 'Record<string, unknown>';
		}
		default:
			return 'unknown';
	}
}

const chunks = [
	'// AUTO-GENERATED from api/schema/api.schema.json — DO NOT EDIT.',
	'// Run `npm run gen:types` (inside web/) to regenerate.',
	''
];

for (const name of Object.keys(defs).sort()) {
	const def = defs[name];
	if (def && def.type === 'object' && def.properties && Object.keys(def.properties).length > 0) {
		chunks.push(`export interface ${name} ${renderType(def, 0)}`);
	} else {
		chunks.push(`export type ${name} = ${renderType(def, 0)};`);
	}
	chunks.push('');
}

const content = chunks.join('\n');
const checkOnly = process.argv.includes('--check');

if (checkOnly) {
	if (!existsSync(outPath)) {
		console.error(`Missing generated types file: ${outPath}`);
		process.exit(1);
	}
	const existing = readFileSync(outPath, 'utf8');
	if (existing !== content) {
		console.error(`Generated types are out of date: ${outPath}. Run 'npm run gen:types'.`);
		process.exit(1);
	}
	console.log('Generated API types are up to date.');
	process.exit(0);
}

mkdirSync(dirname(outPath), { recursive: true });
writeFileSync(outPath, content, 'utf8');
console.log(`Wrote ${outPath} (${Object.keys(defs).length} definitions).`);
