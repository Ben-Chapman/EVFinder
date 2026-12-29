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

import { describe, expect, it } from 'vitest';
import vectors from '../../../catalog/validation-vectors.json';
import {
	WMI_TABLE,
	candidateMakes,
	isHex32Id,
	isValidListingId,
	isVin,
	normalizeListingId,
	normalizeVin,
	type WmiTable
} from '#lib/vin/wmi.ts';

describe('vin/wmi', () => {
	it('validates every shared VIN vector', () => {
		for (const v of vectors.vin) {
			const expected = v.ui === 'valid';
			expect(isVin(v.value), `VIN=${JSON.stringify(v.value)}`).toBe(expected);
			if (expected && v.normalized) {
				expect(normalizeVin(v.value)).toBe(v.normalized);
			}
		}
	});

	it('resolves every seed WMI in WMI_TABLE to its declared candidate makes', () => {
		const expectedSeed: Record<string, readonly string[]> = {
			KM8: ['hyundai'],
			KMH: ['hyundai'],
			'5NM': ['hyundai'],
			'5NP': ['hyundai'],
			'7YA': ['hyundai'],
			KNA: ['kia'],
			KNC: ['kia'],
			KND: ['kia'],
			'5XY': ['kia', 'hyundai'],
			'1FM': ['ford'],
			'1FT': ['ford'],
			'3FM': ['ford'],
			WBA: ['bmw'],
			WBY: ['bmw'],
			WB5: ['bmw'],
			'5UX': ['bmw'],
			'1G1': ['chevrolet'],
			'1GC': ['chevrolet'],
			'1GN': ['chevrolet'],
			'3GN': ['chevrolet'],
			'3GP': ['honda'],
			W1K: ['mercedes-benz'],
			W1N: ['mercedes-benz'],
			'4JG': ['mercedes-benz'],
			'55S': ['mercedes-benz'],
			WDD: ['mercedes-benz'],
			WDC: ['mercedes-benz'],
			WMZ: ['mini'],
			WMW: ['mini'],
			JN1: ['nissan'],
			JN8: ['nissan'],
			'1N4': ['nissan'],
			'7PD': ['rivian'],
			'7FC': ['rivian'],
			JTM: ['subaru'],
			YV4: ['volvo'],
			'7JD': ['volvo']
		};

		for (const [wmi, makes] of Object.entries(expectedSeed)) {
			const vin = `${wmi}KRDDF0SU123456`;
			expect(WMI_TABLE[wmi]).toEqual(makes);
			expect(candidateMakes(vin)).toEqual(makes);
		}
	});

	it('resolves representative Mercedes-Benz BEV VINs to mercedes-benz', () => {
		expect(candidateMakes('W1KFJ1DB4VJ094870')).toEqual(['mercedes-benz']);
		expect(candidateMakes('4JGGM2CB5PA012345')).toEqual(['mercedes-benz']);
		expect(candidateMakes('W1N9M0KB9PN054321')).toEqual(['mercedes-benz']);
	});

	it('resolves a MINI Countryman SE ALL4 VIN to mini, not bmw', () => {
		expect(candidateMakes('WMZ53GA09S7R64823')).toEqual(['mini']);
	});

	it('resolves a GM-built Honda Prologue VIN (3GP) to honda and keeps 3GN on chevrolet', () => {
		expect(candidateMakes('3GPKHWRM6TS516580')).toEqual(['honda']);
		expect(candidateMakes('3GN7DMRP0TS193541')).toEqual(['chevrolet']);
	});

	it('resolves representative Nissan BEV VINs to nissan', () => {
		expect(candidateMakes('JN1AZ2CA8TM302856')).toEqual(['nissan']);
		expect(candidateMakes('JN8BF0BE0SM463952')).toEqual(['nissan']);
		expect(candidateMakes('1N4AZ1BV0SC123456')).toEqual(['nissan']);
	});

	it('resolves representative Rivian BEV VINs to rivian and validates hex32 listing IDs', () => {
		expect(candidateMakes('7PDSGABA0TN012345')).toEqual(['rivian']);
		expect(candidateMakes('7FCTGAAA0TN012345')).toEqual(['rivian']);

		const hex = '945da45599a047cbd4a0c7144fa2b497';
		expect(isVin(hex)).toBe(false);
		expect(isHex32Id(hex)).toBe(true);
		expect(isHex32Id(hex.toUpperCase())).toBe(true);
		expect(normalizeListingId(hex.toUpperCase())).toBe(hex);
		expect(normalizeListingId('km8krddf0su123456')).toBe('KM8KRDDF0SU123456');
		expect(isValidListingId(hex, { hasMake: false })).toBe(false);
		expect(isValidListingId(hex, { hasMake: true })).toBe(true);
		expect(isValidListingId('KM8KRDDF0SU123456', { hasMake: false })).toBe(true);
		expect(isValidListingId('SHORT', { hasMake: true })).toBe(false);
	});

	it('resolves representative Subaru BEV VINs to subaru', () => {
		expect(candidateMakes('JTMBEAGC6VA001543')).toEqual(['subaru']);
		expect(candidateMakes('jtmbdafc9vj036128')).toEqual(['subaru']);
	});

	it('resolves representative Volvo BEV VINs to volvo', () => {
		expect(candidateMakes('7JDDD3VK0TG060655')).toEqual(['volvo']);
		expect(candidateMakes('YV4EK3ZK5T2629281')).toEqual(['volvo']);
		expect(candidateMakes('yv4np3dl3v1003125')).toEqual(['volvo']);
	});

	it('resolves lowercase and padded VINs identically to uppercase', () => {
		expect(isVin('  km8krddf0su123456  ')).toBe(true);
		expect(candidateMakes('km8krddf0su123456')).toEqual(['hyundai']);
		expect(candidateMakes(' 5xykrddf0su123456 ')).toEqual(['kia', 'hyundai']);
	});

	it('returns colliding WMI candidates in declared order from an injected fixture table', () => {
		const fixtureTable: WmiTable = {
			'5XY': ['kia', 'hyundai', 'genesis'],
			ZZZ: ['audi', 'volkswagen']
		};
		expect(candidateMakes('5XYKRDDF0SU123456', fixtureTable)).toEqual([
			'kia',
			'hyundai',
			'genesis'
		]);
		expect(candidateMakes('zzzkrddf0su123456', fixtureTable)).toEqual(['audi', 'volkswagen']);
	});

	it('returns an empty list for unknown WMIs and malformed VINs', () => {
		expect(candidateMakes('9ZZKRDDF0SU123456')).toEqual([]);
		expect(candidateMakes('KM8SHORT')).toEqual([]);
		expect(candidateMakes('KM8KRDDF0SU12345O')).toEqual([]);
		expect(candidateMakes('KM8KRDDF0SU12345I')).toEqual([]);
		expect(candidateMakes('KM8KRDDF0SU12345Q')).toEqual([]);
		expect(candidateMakes('')).toEqual([]);
	});
});
