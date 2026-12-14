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
 * Subaru E2E journeys (UPS-001, radius-driven dealer set) on the offline fixture server:
 * - Picker lists Subaru alphabetically with Solterra, Trailseeker and Uncharted
 * - Solterra search at 90210 -> rows, swatches, MSRP disclaimer, Builds, Map pins, Window Sticker
 * - Standalone VIN-only link with explicit `make=subaru` and bare WMI (`JTM`) auto-resolution
 * - A ZIP with no Subaru retailer inside the radius renders the clean no-inventory empty state
 */

const SUBARU_IMAGE_HOST = "s7d1.scene7.com";
const ALLOWED_EXTERNAL_HOSTS = [
  "plausible.io",
  "cartocdn.com",
  SUBARU_IMAGE_HOST,
];
const DETAIL_VIN = "JTMBEAGC6VA001543";
const DISCLAIMER_FRAGMENT = "manufacturer's suggested retail prices (MSRP)";
const EXPECTED_MODELS = ["Solterra", "Trailseeker", "Uncharted"] as const;

test.describe("Subaru core E2E journeys", () => {
  test("picker lists Subaru with 3 models -> Solterra search -> Builds, Map, swatches, disclaimer, and Window Sticker", async ({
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

    // 1. Picker: Subaru sorts after Mercedes-Benz and before Volkswagen, with all 3 models.
    await page.goto("/");
    await page.locator("[data-model-picker]").click();
    const isDesktop = (page.viewportSize()?.width ?? 0) >= 768;
    if (isDesktop) {
      const makesRail = page.locator('ul[aria-label="Makes"]');
      await expect(makesRail).toBeVisible();
      const makeNames = (await makesRail.locator("button").allInnerTexts()).map(
        (t) => t.replace(/\d+$/, "").trim(),
      );
      const subaruIdx = makeNames.indexOf("Subaru");
      expect(subaruIdx).toBeGreaterThan(makeNames.indexOf("Mercedes-Benz"));
      expect(subaruIdx).toBeLessThan(makeNames.indexOf("Volkswagen"));

      await makesRail.getByRole("button", { name: /^Subaru/ }).click();
      const modelsPane = page.locator('ul[aria-label="Makes"] + div');
      await expect(modelsPane.locator("button[aria-pressed]")).toHaveCount(3);
      for (const modelName of EXPECTED_MODELS) {
        await expect(modelsPane).toContainText(modelName);
      }
    } else {
      const sheet = page.getByRole("dialog");
      await expect(sheet).toBeVisible();
      const pickerSearch = sheet.getByPlaceholder(
        /Search \d+ EVs by make or model/,
      );
      await pickerSearch.fill("Subaru");
      await expect(sheet.locator("button[aria-pressed]")).toHaveCount(3);
      await pickerSearch.fill("");
    }
    await page.getByRole("button", { name: /^Done/ }).click();

    // 2. Select Solterra and search 90210.
    await chooseModelOnLanding(page, "Solterra", /^Subaru Solterra/);
    await page.getByLabel("ZIP code").fill("90210");
    await page
      .getByRole("button", { name: "Search", exact: true })
      .first()
      .click();

    await expect(page).toHaveURL(
      /\/inventory\/subaru\/solterra\?zip=90210&radius=25/,
    );
    await expect(page).toHaveTitle(
      /Subaru Solterra Inventory \| The EV Finder/,
    );
    const rows = await resultRows(page);
    await expect(rows.first()).toBeVisible();
    expect(await rows.count()).toBeGreaterThan(3);
    expect(inventoryRequests.length).toBe(1);

    const firstRowChips = rows.first().locator(".chip");
    expect(await firstRowChips.count()).toBeGreaterThanOrEqual(1);
    await expect(firstRowChips.first()).not.toHaveClass(/\bnone\b/);

    // 3. Builds view: hotlinked renders from Subaru's Scene7 CDN.
    await page.getByRole("tab", { name: "Builds" }).click();
    await expect(page).toHaveURL(/view=builds/);
    const cardImg = page.locator(".media.card img.render").first();
    await expect(cardImg).toBeVisible();
    await expect(cardImg).toHaveAttribute(
      "src",
      new RegExp(`^https://${SUBARU_IMAGE_HOST}/`),
    );

    // 4. Map view: dealer coordinates come from the dealer-distance lookup.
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

    // 5. Compare -> open Window Sticker for the first vehicle.
    await page.getByRole("tab", { name: "Compare" }).click();
    await expect(page).toHaveURL(/view=table/);
    // Row centre lands on the MSRP info button at this width; click the Vehicle cell button.
    if (await isWideLayout(page)) {
      await page
        .locator("tbody tr")
        .first()
        .getByRole("button", { name: /^\d{4} Solterra/ })
        .first()
        .click();
    } else {
      await openFirstVehicle(page);
    }
    const dialog = page.getByRole("dialog");
    await expect(dialog).toBeVisible();
    await expect(page).toHaveURL(/[?&]vin=JTM/);
    const firstVin = new URL(page.url()).searchParams.get("vin") ?? "";
    expect(firstVin).toMatch(/^JTM[A-HJ-NPR-Z0-9]{14}$/);
    await expect(dialog).toContainText(firstVin);
    await expect(dialog).toContainText("MSRP");
    await expect(dialog).toContainText(/Subaru/);
    const optionsSection = dialog.locator(
      'section[aria-label="Options & packages"]',
    );
    await expect(optionsSection).toBeVisible();
    await expect(optionsSection).not.toContainText("<sup>");
    const heroImg = dialog.locator(".media.hero img.render").first();
    await expect(heroImg).toBeVisible();
    await expect(heroImg).toHaveAttribute(
      "src",
      new RegExp(`^https://${SUBARU_IMAGE_HOST}/`),
    );

    await page.keyboard.press("Escape");

    await expect(dialog).toBeHidden();

    const disclaimerBtn = page
      .getByRole("button", { name: "Pricing disclaimer" })
      .first();

    await disclaimerBtn.click();

    await expect(page.getByText(DISCLAIMER_FRAGMENT)).toBeVisible();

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
        `Subaru journey: unexpected third-party host ${host}`,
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

  test("standalone VIN-only links resolve via make param and via bare WMI JTM without inventory search calls", async ({
    page,
  }) => {
    await installOfflineRoutes(page);
    const consoleErrors: string[] = [];
    const inventoryRequests: string[] = [];
    page.on("console", (msg) => {
      if (msg.type() === "error") consoleErrors.push(msg.text());
    });
    page.on("request", (req) => {
      if (req.url().includes("/api/v1/inventory/"))
        inventoryRequests.push(req.url());
    });

    for (const url of [
      `/search?vin=${DETAIL_VIN}&make=subaru`,
      `/search?vin=${DETAIL_VIN}`,
    ]) {
      inventoryRequests.length = 0;
      await page.goto(url);
      const dialog = page.getByRole("dialog");
      await expect(dialog, url).toBeVisible();
      await expect(dialog, url).toContainText(DETAIL_VIN);
      await expect(dialog, url).toContainText("Solterra");
      const heroImg = dialog.locator(".media.hero img.render").first();
      await expect(heroImg, url).toHaveAttribute(
        "src",
        new RegExp(`^https://${SUBARU_IMAGE_HOST}/`),
      );
      expect(
        inventoryRequests,
        `${url} should not trigger inventory search`,
      ).toEqual([]);
    }

    expect(consoleErrors).toEqual([]);
  });

  test("ZIP 99950 with no Subaru retailer in range shows the clean empty state", async ({
    page,
  }) => {
    await installOfflineRoutes(page);
    const consoleErrors: string[] = [];
    page.on("console", (msg) => {
      if (msg.type() === "error") consoleErrors.push(msg.text());
    });

    await page.goto("/inventory/subaru/solterra?zip=99950&radius=25");
    await expect(
      page.getByRole("heading", { name: /No Inventory Available/i }),
    ).toBeVisible();
    expect(consoleErrors).toEqual([]);
  });
});
