# Diagnostic Rules Reference

## Audio

### Missing sound node
- **Trigger**: No node with `sound`, `audio` or compatible containing `simple-audio-card` found.
- **Severity**: critical
- **Suggestion**: Add a `sound` node with platform-specific codec binding.

### Missing DAI links
- **Trigger**: `simple-audio-card` compatible present but no `dai-link` children.
- **Severity**: warning
- **Suggestion**: Add `simple-audio-card,cpu` and `simple-audio-card,codec` subnodes.

### Headphone detection inverted
- **Trigger**: `hp-det-invert = <1>`
- **Severity**: warning
- **Suggestion**: Verify jack wiring; invert if headphones detected when unplugged.

### Missing codec clocks
- **Trigger**: Codec node with no `clocks` or `clock-names` property and no children.
- **Severity**: low (informational)
- **Note**: Some codecs are children of MFD PMICs and inherit clocks from the parent.

## Display

### Panel disabled
- **Trigger**: `status = "disabled"` on panel node.
- **Severity**: critical
- **Suggestion**: Remove or set to `"okay"`.

### Missing display-timings
- **Trigger**: No `display-timings` child under panel node.
- **Severity**: warning
- **Suggestion**: Add timing entry with `hactive` and `vactive`.

### Unusual DSI lanes
- **Trigger**: `dsi,lanes` outside 1–4.
- **Severity**: warning

## USB

### Controller disabled
- **Trigger**: `status = "disabled"` on USB controller.
- **Severity**: warning

### Invalid dr-mode
- **Trigger**: `dr-mode` not in (`host`, `peripheral`, `otg`).
- **Severity**: warning

### Missing phys
- **Trigger**: No `phys` property on DWC3/EHCI/OHCI node.
- **Severity**: warning
- **Note**: Some SoCs use fixed internal PHY references in the driver; this is a heuristic.

## Controls

### Missing gpio-keys
- **Trigger**: No `gpio-keys` node found.
- **Severity**: warning

### Button without gpios
- **Trigger**: `gpio-keys` child missing `gpios` property.
- **Severity**: warning

### Missing joypad
- **Trigger**: No `odroidgo3-joypad`, `odroidgo2-joypad` or `adc-joystick` found.
- **Severity**: low
- **Note**: Some devices use generic `gpio-keys` instead of a dedicated joypad driver.

## Power

### Unsafe charge voltage
- **Trigger**: `charge-voltage` > 4,500,000 µV.
- **Severity**: critical
- **Risk**: high — potential battery damage.

### Battery node disabled
- **Trigger**: `status = "disabled"` on battery node.
- **Severity**: warning

## Storage

### Storage controller disabled
- **Trigger**: `status = "disabled"` on MMC/SDHCI node.
- **Severity**: warning

### Unexpected bus-width
- **Trigger**: `bus-width` not 1, 4 or 8.
- **Severity**: warning

## Reference Comparison

When a reference DTB is supplied, the engine also generates findings for every differing property. Severity is elevated for `status`, `gpios`, `reg`, `phandle` and `clocks` changes.

All findings are categorised as:
- `structural_error` — violates device tree specification or binding
- `reference_mismatch` — differs from a known-good reference
- `suspected_runtime` — heuristic flag that may or may not cause a failure
