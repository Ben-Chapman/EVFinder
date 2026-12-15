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
 * - Upstream search outage (ZIP 99929) renders the retryable error with Retry, never no-inventory
 * - Cold shared Honda VIN link (no search snapshot) renders the not-available state cleanly
 */

const HONDA_IMAGE_HOST = "automobiles.honda.com";
const OUTAGE_ZIP = "99929";
const COLD_HONDA_VIN = "3GPKHURM0TS000404";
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

  test("upstream outage shows a retryable error with Retry, never no-inventory", async ({
    page,
  }) => {
    await installOfflineRoutes(page);
    const consoleErrors: string[] = [];
    const pageErrors: string[] = [];
    page.on("console", (msg) => {
      if (msg.type() !== "error") return;
      const locUrl = msg.location().url;
      if (
        /^Failed to load resource: the server responded with a status of 502\b/.test(
          msg.text(),
        ) &&
        locUrl.includes("/api/v1/inventory/honda/prologue") &&
        locUrl.includes(`zip=${OUTAGE_ZIP}`)
      ) {
        return;
      }
      consoleErrors.push(msg.text());
    });
    page.on("pageerror", (err) => pageErrors.push(err.message));

    const firstOutage = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/inventory/honda/prologue") &&
        res.url().includes(`zip=${OUTAGE_ZIP}`),
    );
    await page.goto(`/inventory/honda/prologue?zip=${OUTAGE_ZIP}&radius=25`);
    expect((await firstOutage).status()).toBe(502);

    const alert = page
      .getByRole("alert")
      .filter({ hasText: "Hmm, There's Been an Error" });
    await expect(alert).toBeVisible();
    await expect(alert).toContainText("Honda inventory");
    const retryBtn = alert.getByRole("button", { name: "Retry" });
    await expect(retryBtn).toBeVisible();
    await expect(
      page.getByRole("heading", { name: /No Inventory Available/i }),
    ).toHaveCount(0);

    // Clicking Retry re-issues the inventory request and stays in the retryable error state.
    const retriedOutage = page.waitForResponse(
      (res) =>
        res.url().includes("/api/v1/inventory/honda/prologue") &&
        res.url().includes(`zip=${OUTAGE_ZIP}`),
    );
    await retryBtn.click();
    expect((await retriedOutage).status()).toBe(502);
    await expect(alert).toBeVisible();
    await expect(retryBtn).toBeVisible();
    await expect(
      page.getByRole("heading", { name: /No Inventory Available/i }),
    ).toHaveCount(0);

    expect(pageErrors).toEqual([]);
    expect(consoleErrors).toEqual([]);
  });

  test("cold shared Honda VIN link shows the not-available state with no page errors", async ({
    page,
  }) => {
    await installOfflineRoutes(page);
    const consoleErrors: string[] = [];
    const pageErrors: string[] = [];
    const inventoryRequests: string[] = [];
    page.on("console", (msg) => {
      if (msg.type() !== "error") return;
      if (
        /^Failed to load resource: the server responded with a status of 404\b/.test(
          msg.text(),
        ) &&
        msg.location().url.includes(`/api/v1/vin/honda/${COLD_HONDA_VIN}`)
      ) {
        return;
      }
      consoleErrors.push(msg.text());
    });
    page.on("pageerror", (err) => pageErrors.push(err.message));
    page.on("request", (req) => {
      if (req.url().includes("/api/v1/inventory/"))
        inventoryRequests.push(req.url());
    });

    // Confirm the cold VIN genuinely returns 404 VIN_UNRESOLVABLE (no warm search snapshot).
    const probe = await page.request.get(
      `/api/v1/vin/honda/${COLD_HONDA_VIN}`,
    );
    expect(probe.status()).toBe(404);
    expect(
      ((await probe.json()) as { error?: { code?: string } }).error?.code,
    ).toBe("VIN_UNRESOLVABLE");

    for (const url of [
      `/search?vin=${COLD_HONDA_VIN}&make=honda`,
      `/search?vin=${COLD_HONDA_VIN}`,
    ]) {
      inventoryRequests.length = 0;
      const vinResPromise = page.waitForResponse((res) =>
        res.url().includes(`/api/v1/vin/honda/${COLD_HONDA_VIN}`),
      );
      await page.goto(url);
      expect((await vinResPromise).status(), url).toBe(404);

      const dialog = page.getByRole("dialog");
      await expect(dialog, url).toBeVisible();
      await expect(dialog, url).toContainText(COLD_HONDA_VIN);
      const alert = dialog.getByRole("alert");
      await expect(alert, url).toBeVisible();
      await expect(alert, url).toContainText(
        "This vehicle is no longer listed",
      );
      await expect(alert, url).toContainText(
        "It may have sold, or the dealer removed the listing.",
      );
      await expect(
        dialog.getByRole("link", { name: "Start a search" }),
        url,
      ).toHaveAttribute("href", "/");
      await expect(
        dialog.getByRole("button", { name: "Retry" }),
        url,
      ).toHaveCount(0);
      expect(
        inventoryRequests,
        `${url} should not trigger inventory search`,
      ).toEqual([]);
    }

    expect(pageErrors).toEqual([]);
    expect(consoleErrors).toEqual([]);
  });
});
