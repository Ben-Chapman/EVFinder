# Changelog

## [2.8.0](https://github.com/Ben-Chapman/EVFinder/compare/v2.7.0...v2.8.0) (2026-12-30)


### Features

* **lucid:** add Lucid Air and Gravity inventory with upcoming Cosmos and Earth model pages ([9b7766c](https://github.com/Ben-Chapman/EVFinder/commit/9b7766c613ec2f1ea8897a9e0b4fe859ed56a922))
* **web:** pin nearby direct-sales delivery centers on the map while keeping regional direct-delivery inventory accessible ([9b7766c](https://github.com/Ben-Chapman/EVFinder/commit/9b7766c613ec2f1ea8897a9e0b4fe859ed56a922))


### Bug Fixes

* **web:** format dealer and delivery-center phone numbers in Dealers view and Window Sticker ([9b7766c](https://github.com/Ben-Chapman/EVFinder/commit/9b7766c613ec2f1ea8897a9e0b4fe859ed56a922))

## [2.7.0](https://github.com/Ben-Chapman/EVFinder/compare/v2.6.0...v2.7.0) (2026-12-30)


### Features

* **volvo:** add Volvo EX30, EX40, EX60, and EX90 inventory ([b88cf7d](https://github.com/Ben-Chapman/EVFinder/commit/b88cf7d232bc3691d67bd5078f98733aa0a9c2b6))
* **web:** use the varied-square multi-vehicle landing mosaic across desktop, tablet, and phone viewports ([b88cf7d](https://github.com/Ben-Chapman/EVFinder/commit/b88cf7d232bc3691d67bd5078f98733aa0a9c2b6))

## [2.6.0](https://github.com/Ben-Chapman/EVFinder/compare/v2.5.0...v2.6.0) (2026-12-29)


### Features

* **web:** display multi-vehicle landing selections as a full-bleed mosaic on mobile portrait and landscape ([e95c116](https://github.com/Ben-Chapman/EVFinder/commit/e95c11653849f9d6902699332f652b35417cc291))
* **web:** enlarge model year and identical-build count chips on grouped build cards ([e95c116](https://github.com/Ben-Chapman/EVFinder/commit/e95c11653849f9d6902699332f652b35417cc291))

## [2.5.0](https://github.com/Ben-Chapman/EVFinder/compare/v2.4.0...v2.5.0) (2026-12-28)


### Features

* **rivian:** add Rivian R1S and R1T ready-to-deliver inventory with pricing, options, paint swatches, and multi-angle renders ([86c5106](https://github.com/Ben-Chapman/EVFinder/commit/86c5106d200b43691a80c999e908d9213c3fe908))
* **rivian:** show a build-to-order notice linking to rivian.com/r2 on the Rivian R2 page ([86c5106](https://github.com/Ben-Chapman/EVFinder/commit/86c5106d200b43691a80c999e908d9213c3fe908))
* **web:** extend the landing showcase hero full-bleed behind a transparent header and footer ([86c5106](https://github.com/Ben-Chapman/EVFinder/commit/86c5106d200b43691a80c999e908d9213c3fe908))
* **web:** replace stacked result-cap banners with an auto-hiding floating toast and info toggle ([86c5106](https://github.com/Ben-Chapman/EVFinder/commit/86c5106d200b43691a80c999e908d9213c3fe908))
* **web:** support direct-to-consumer manufacturers and VIN-less listing IDs across Compare, Builds, Map, Dealers, Comparator, and vehicle details ([86c5106](https://github.com/Ben-Chapman/EVFinder/commit/86c5106d200b43691a80c999e908d9213c3fe908))


### Bug Fixes

* **web:** remove Comparator vehicles for models dropped from a new search while keeping remaining models ([86c5106](https://github.com/Ben-Chapman/EVFinder/commit/86c5106d200b43691a80c999e908d9213c3fe908))
* **web:** wrap Window Sticker footer action buttons cleanly on mobile without overflowing button borders ([86c5106](https://github.com/Ben-Chapman/EVFinder/commit/86c5106d200b43691a80c999e908d9213c3fe908))

## [2.4.0](https://github.com/Ben-Chapman/EVFinder/compare/v2.3.1...v2.4.0) (2026-12-22)


### Features

* **web:** add a /models directory listing all supported electric vehicles by manufacturer and body style ([c4f5f1a](https://github.com/Ben-Chapman/EVFinder/commit/c4f5f1a5c10a878b5c1ace2705bc54820272a8aa))


### Bug Fixes

* **seo:** exclude disabled models from sitemap.xml, omit daily lastmod, and declare the sitemap in robots.txt ([c4f5f1a](https://github.com/Ben-Chapman/EVFinder/commit/c4f5f1a5c10a878b5c1ace2705bc54820272a8aa))
* **seo:** return HTTP 404 for unknown inventory URLs and consolidate legacy redirects to a single hop ([c4f5f1a](https://github.com/Ben-Chapman/EVFinder/commit/c4f5f1a5c10a878b5c1ace2705bc54820272a8aa))
* **web:** stop duplicating meta description tags after hydration ([c4f5f1a](https://github.com/Ben-Chapman/EVFinder/commit/c4f5f1a5c10a878b5c1ace2705bc54820272a8aa))

## [2.3.1](https://github.com/Ben-Chapman/EVFinder/compare/v2.3.0...v2.3.1) (2026-12-20)


### Bug Fixes

* **api:** show the GMC Hummer EV Velocity Ember interior color instead of the color-not-found swatch ([6543398](https://github.com/Ben-Chapman/EVFinder/commit/6543398f04922d23eb6c9925576da40a60aeb500))
* **web:** keep the difference-from-MSRP chip fully visible in the Compare table for six-figure MSRPs ([6543398](https://github.com/Ben-Chapman/EVFinder/commit/6543398f04922d23eb6c9925576da40a60aeb500))

## [2.3.0](https://github.com/Ben-Chapman/EVFinder/compare/v2.2.0...v2.3.0) (2026-12-15)


### Features

* **api:** refuse to start a deploy that has GM, Honda or Nissan enabled without the inventory relay ([00c7e43](https://github.com/Ben-Chapman/EVFinder/commit/00c7e4390eacadc6fb0c56fbe29f48e762a13af8))
* **catalog:** add Honda Prologue inventory ([5a8c8e2](https://github.com/Ben-Chapman/EVFinder/commit/5a8c8e2a3cbbcb7e0de1815285fcdceb6a50de23))
* **catalog:** add Nissan LEAF and ARIYA inventory ([5a8c8e2](https://github.com/Ben-Chapman/EVFinder/commit/5a8c8e2a3cbbcb7e0de1815285fcdceb6a50de23))

## [2.2.0](https://github.com/Ben-Chapman/EVFinder/compare/v2.1.0...v2.2.0) (2026-12-14)


### Features

* **catalog:** search new MINI Countryman SE ALL4 inventory ([b9f838f](https://github.com/Ben-Chapman/EVFinder/commit/b9f838f3b5b7cc8e315fb247aea143a2a2f119d2))
* **catalog:** search new Subaru Solterra, Trailseeker and Uncharted inventory ([b9f838f](https://github.com/Ben-Chapman/EVFinder/commit/b9f838f3b5b7cc8e315fb247aea143a2a2f119d2))
* **web:** add showcase photos for Subaru and MINI models ([b9f838f](https://github.com/Ben-Chapman/EVFinder/commit/b9f838f3b5b7cc8e315fb247aea143a2a2f119d2))
* **web:** recognise Subaru and MINI VINs in VIN search ([b9f838f](https://github.com/Ben-Chapman/EVFinder/commit/b9f838f3b5b7cc8e315fb247aea143a2a2f119d2))


### Bug Fixes

* **api:** Chevrolet, GMC and Cadillac searches return results again ([ac15a80](https://github.com/Ben-Chapman/EVFinder/commit/ac15a80469c2eb4f953bf3f6c542517e0ab0aaf8))
* **web:** hide N/A in the comparator when a vehicle has no model name ([c8564ae](https://github.com/Ben-Chapman/EVFinder/commit/c8564aec547fceada5168cdc1c5dc0ce727a54de))
* **web:** retired and disabled model pages no longer show an error page ([c8564ae](https://github.com/Ben-Chapman/EVFinder/commit/c8564aec547fceada5168cdc1c5dc0ce727a54de))

## [2.1.0](https://github.com/Ben-Chapman/EVFinder/compare/v2.0.0...v2.1.0) (2026-12-13)


### Features

* **catalog:** zoom model thumbnails around the photo focus point in the model selector thumbnail images ([bd35afb](https://github.com/Ben-Chapman/EVFinder/commit/bd35afbbd725deb18a62b4ec569311366f4c4280))
* **seo:** prerender home and model pages and add share cards ([bd35afb](https://github.com/Ben-Chapman/EVFinder/commit/bd35afbbd725deb18a62b4ec569311366f4c4280))
* **web:** share cards now show the vehicle being shared ([bd35afb](https://github.com/Ben-Chapman/EVFinder/commit/bd35afbbd725deb18a62b4ec569311366f4c4280))
* **web:** widen the comparator on desktop ([bd35afb](https://github.com/Ben-Chapman/EVFinder/commit/bd35afbbd725deb18a62b4ec569311366f4c4280))


### Bug Fixes

* **web:** match the wordmark EV to the evfinder green ([bd35afb](https://github.com/Ben-Chapman/EVFinder/commit/bd35afbbd725deb18a62b4ec569311366f4c4280))

## [2.0.0](https://github.com/Ben-Chapman/EVFinder/compare/v1.30.7...v2.0.0) (2026-12-11)


### ⚠ BREAKING CHANGES

* rewrite EVFinder 2.0 on FastAPI and SvelteKit 3 / Svelte 5

### Features

* **audi:** add Audi e-tron inventory and VIN detail adapter ([281a7e9](https://github.com/Ben-Chapman/EVFinder/commit/281a7e9aa4be48e340224109429e09299304ea10))
* **bmw:** add BMW i inventory and VIN detail adapter ([281a7e9](https://github.com/Ben-Chapman/EVFinder/commit/281a7e9aa4be48e340224109429e09299304ea10))
* **ford:** add Ford agent inventory adapter for Mustang Mach-E ([281a7e9](https://github.com/Ben-Chapman/EVFinder/commit/281a7e9aa4be48e340224109429e09299304ea10))
* **genesis:** add Genesis EV inventory adapter for GV60 and Electrified GV70 ([281a7e9](https://github.com/Ben-Chapman/EVFinder/commit/281a7e9aa4be48e340224109429e09299304ea10))
* **geo:** add offline Overture Maps dealer location registry and accuracy-tiered dealer geo resolver ([281a7e9](https://github.com/Ben-Chapman/EVFinder/commit/281a7e9aa4be48e340224109429e09299304ea10))
* **gm:** add shared GM AEC inventory adapter for Chevrolet, GMC, and Cadillac EVs ([281a7e9](https://github.com/Ben-Chapman/EVFinder/commit/281a7e9aa4be48e340224109429e09299304ea10))
* **hyundai:** add Hyundai EV inventory adapter for IONIQ 5, IONIQ 5 N, IONIQ 6, IONIQ 9, and Kona Electric ([281a7e9](https://github.com/Ben-Chapman/EVFinder/commit/281a7e9aa4be48e340224109429e09299304ea10))
* **kia:** add Kia EV inventory adapter for EV3, EV6, EV9, and Niro EV ([281a7e9](https://github.com/Ben-Chapman/EVFinder/commit/281a7e9aa4be48e340224109429e09299304ea10))
* **map:** add full-width MapLibre GL dealer map with clustered pins, ZIP origin marker, radius ring, and toggleable dealer list ([281a7e9](https://github.com/Ben-Chapman/EVFinder/commit/281a7e9aa4be48e340224109429e09299304ea10))
* **mercedes-benz:** add Mercedes-Benz USA and Maybach EV adapter ([281a7e9](https://github.com/Ben-Chapman/EVFinder/commit/281a7e9aa4be48e340224109429e09299304ea10))
* rewrite EVFinder 2.0 on FastAPI and SvelteKit 3 / Svelte 5 ([281a7e9](https://github.com/Ben-Chapman/EVFinder/commit/281a7e9aa4be48e340224109429e09299304ea10))
* **search:** support cross-shopping up to 5 EVs in one search with declarative YAML catalog and compact shareable URLs ([281a7e9](https://github.com/Ben-Chapman/EVFinder/commit/281a7e9aa4be48e340224109429e09299304ea10))
* **ui:** add Compare, Builds, Map, and Dealers views with collapsible facets, paint swatches, and responsive light/dark layouts ([281a7e9](https://github.com/Ben-Chapman/EVFinder/commit/281a7e9aa4be48e340224109429e09299304ea10))
* **ui:** add side-by-side VIN Comparator for up to 5 starred vehicles with shareable links ([281a7e9](https://github.com/Ben-Chapman/EVFinder/commit/281a7e9aa4be48e340224109429e09299304ea10))
* **ui:** add Window Sticker drawer with swipeable photo carousel, packages/options, and compact tilde-delimited share links ([281a7e9](https://github.com/Ben-Chapman/EVFinder/commit/281a7e9aa4be48e340224109429e09299304ea10))
* **volkswagen:** add Volkswagen ID inventory and vehicle detail adapter ([281a7e9](https://github.com/Ben-Chapman/EVFinder/commit/281a7e9aa4be48e340224109429e09299304ea10))


### Performance Improvements

* **api:** add GCS L2 cache tier ([281a7e9](https://github.com/Ben-Chapman/EVFinder/commit/281a7e9aa4be48e340224109429e09299304ea10))
* **web:** optimize showcase photography with SSIMULACRA2-calibrated AVIF and WebP renditions and automated PR image optimization ([281a7e9](https://github.com/Ben-Chapman/EVFinder/commit/281a7e9aa4be48e340224109429e09299304ea10))
