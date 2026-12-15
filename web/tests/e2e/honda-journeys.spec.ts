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

import { expect, test } from "@playwright/test";
import {
  chooseModelOnLanding,
  installOfflineRoutes,
  isWideLayout,
  openFirstVehicle,
  resultRows,
} from "./helpers.ts";

/**
 * Honda E2E journeys (UPS-001, one request per model year) on the offline fixture server:
 * - Picker lists Honda alphabetically with its single model, Prologue
 * - Prologue search at 90210 -> rows, Builds (hotlinked renders), Map pins, Compare, VIN dialog
 * - A ZIP with no Honda dealer inside the radius renders the clean no-inventory empty state
 */

const HONDA_IMAGE_HOST = "automobiles.honda.com";
const ALLOWED_EXTERNAL_HOSTS = [
  "plausible.io",
  "cartocdn.com",
  HONDA_IMAGE_HOST,
];

test.describe("Honda core E2E journeys", () => {
  test("picker lists Honda with Prologue -> search -> Builds, Map and the VIN dialog", async ({
    page,
    browserName,
  }) => {
    const externalHosts = await installOfflineRoutes(page);

    const consoleErrors: string[] = [];
    const pageErrors: string[] = [];
    page.on("console", (msg) => {
      if (msg.type() === "error") consoleErrors.push(msg.text());
    });
    page.on("pageerror", (err) => pageErrors.push(err.message));
    await page.addInitScript(() => {
      (window as unknown as { __cspViolations: string[] }).__cspViolations = [];
      document.addEventListener("securitypolicyviolation", (ev) => {
        (
          window as unknown as { __cspViolations: string[] }
        ).__cspViolations.push(`${ev.violatedDirective}:${ev.blockedURI}`);
      });
    });

    const inventoryRequests: string[] = [];
    const externalUrls: string[] = [];
    page.on("request", (req) => {
      const url = req.url();
      if (url.includes("/api/v1/inventory/")) inventoryRequests.push(url);
      if (/^https?:\/\/(?!127\.0\.0\.1|localhost)/i.test(url))
        externalUrls.push(url);
    });

    // 1. Picker: Honda sorts after GMC and before Kia, with exactly one model.
    await page.goto("/");
    await page.locator("[data-model-picker]").click();
    const isDesktop = (page.viewportSize()?.width ?? 0) >= 768;
    if (isDesktop) {
      const makesRail = page.locator('ul[aria-label="Makes"]');
      await expect(makesRail).toBeVisible();
      const makeNames = (await makesRail.locator("button").allInnerTexts()).map(
        (t) => t.replace(/\d+$/, "").trim(),
      );
      const hondaIdx = makeNames.indexOf("Honda");
      expect(hondaIdx).toBeGreaterThan(makeNames.indexOf("GMC"));
      expect(hondaIdx).toBeLessThan(makeNames.indexOf("Kia"));

      await makesRail.getByRole("button", { name: /^Honda/ }).click();
      const modelsPane = page.locator('ul[aria-label="Makes"] + div');
      await expect(modelsPane.locator("button[aria-pressed]")).toHaveCount(1);
      await expect(modelsPane).toContainText("Prologue");
    } else {
      const sheet = page.getByRole("dialog");
      await expect(sheet).toBeVisible();
      const pickerSearch = sheet.getByPlaceholder(
        /Search \d+ EVs by make or model/,
      );
      await pickerSearch.fill("Honda");
      await expect(sheet.locator("button[aria-pressed]")).toHaveCount(1);
      await pickerSearch.fill("");
    }
    await page.getByRole("button", { name: /^Done/ }).click();

    // 2. Select Prologue and search 90210.
    await chooseModelOnLanding(page, "Prologue", /^Honda Prologue/);
    await page.getByLabel("ZIP code").fill("90210");
    await page
      .getByRole("button", { name: "Search", exact: true })
      .first()
      .click();

    await expect(page).toHaveURL(
      /\/inventory\/honda\/prologue\?zip=90210&radius=25/,
    );
    await expect(page).toHaveTitle(/Honda Prologue Inventory \| The EV Finder/);
    const rows = await resultRows(page);
    await expect(rows.first()).toBeVisible();
    expect(await rows.count()).toBeGreaterThan(3);
    expect(inventoryRequests.length).toBe(1);

    // 3. Builds view: renders hotlinked from Honda's configurator image path.
    await page.getByRole("tab", { name: "Builds" }).click();
    await expect(page).toHaveURL(/view=builds/);
    const cardImg = page.locator(".media.card img.render").first();
    await expect(cardImg).toBeVisible();
    await expect(cardImg).toHaveAttribute(
      "src",
      new RegExp(`^https://${HONDA_IMAGE_HOST}/`),
    );

    // 4. Map view: Honda reports exact dealer coordinates.
    await page.getByRole("tab", { name: "Map" }).click();
    await expect(page).toHaveURL(/view=map/);
    await expect(
      page.getByRole("region", { name: "Dealer map" }),
    ).toBeVisible();
    const mapCanvas = page.locator(".maplibregl-canvas");
    if (browserName !== "firefox") {
      await expect(mapCanvas).toBeVisible();
    } else {
      await expect(
        mapCanvas.or(
          page.getByText("Map unavailable. Use the Dealers view instead."),
        ),
      ).toBeVisible();
    }
    if (await mapCanvas.isVisible()) {
      const dealerPins = page.locator("button.evf-pin");
      await expect(dealerPins.first()).toBeVisible();
      const pinSummary = await dealerPins.evaluateAll((pins) =>
        pins.map((pin) => ({
          precision: pin.getAttribute("data-precision"),
          text: (pin.textContent ?? "").trim(),
        })),
      );
      expect(pinSummary.length).toBeGreaterThan(0);
      for (const pin of pinSummary) {
        expect(pin.precision).toBe("EXACT");
        expect(pin.text).toMatch(/^\d+/);
      }
    }

    // 5. Compare -> open the first vehicle's dialog (served from the search snapshot).
    await page.getByRole("tab", { name: "Compare" }).click();
    await expect(page).toHaveURL(/view=table/);
    if (await isWideLayout(page)) {
      await page
        .locator("tbody tr")
        .first()
        .getByRole("button", { name: /^\d{4} Prologue/ })
        .first()
        .click();
    } else {
      await openFirstVehicle(page);
    }
    const dialog = page.getByRole("dialog");
    await expect(dialog).toBeVisible();
    await expect(page).toHaveURL(/[?&]vin=3GP/);
    const firstVin = new URL(page.url()).searchParams.get("vin") ?? "";
    expect(firstVin).toMatch(/^3GP[A-HJ-NPR-Z0-9]{14}$/);
    await expect(dialog).toContainText(firstVin);
    await expect(dialog).toContainText(/Honda/);
    await page.keyboard.press("Escape");
    await expect(dialog).toBeHidden();

    for (const extUrl of externalUrls) {
      expect(
        extUrl,
        `External request leaked ZIP 90210: ${extUrl}`,
      ).not.toContain("90210");
    }
    for (const host of externalHosts) {
      expect(
        ALLOWED_EXTERNAL_HOSTS.some(
          (allowed) => host === allowed || host.endsWith(`.${allowed}`),
        ),
        `Honda journey: unexpected third-party host ${host}`,
      ).toBe(true);
    }
    expect(
      await page.evaluate(
        () =>
          (window as unknown as { __cspViolations?: string[] })
            .__cspViolations ?? [],
      ),
    ).toEqual([]);
    expect(pageErrors).toEqual([]);
    expect(consoleErrors).toEqual([]);
  });

  test("ZIP 99950 with no Honda dealer in range shows the clean empty state", async ({
    page,
  }) => {
    await installOfflineRoutes(page);
    const consoleErrors: string[] = [];
    page.on("console", (msg) => {
      if (msg.type() === "error") consoleErrors.push(msg.text());
    });

    await page.goto("/inventory/honda/prologue?zip=99950&radius=25");
    await expect(
      page.getByRole("heading", { name: /No Inventory Available/i }),
    ).toBeVisible();
    expect(consoleErrors).toEqual([]);
  });
});
