# Changelog

## Unreleased

## 1.0.0 - 2026-12-27

### Added

- Garage heat pumps have their own minimum duration for automatic heating runs. Price-aware heating uses it when comparing cheaper periods and keeps running through a price change until the minimum is met. Temperature and door protections still take priority.

### Changed

- Flexible scheduling for electric and hydronic floor heating now considers cheaper runs before sustained high prices, even when a later price spike is higher. For concrete floors on any foundation, ThermalPilot can use up to 30 days of existing observations to identify slow-warming rooms and start heating the previous evening in freezing weather.
