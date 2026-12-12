type Color = readonly [red: number, green: number, blue: number];

const black: Color = [0, 0, 0];
const white: Color = [255, 255, 255];
const darkInk: Color = [18, 44, 36];
const lightInk: Color = [249, 252, 242];
const darkMuted: Color = [54, 85, 72];
const lightMuted: Color = [183, 215, 202];

function mix(night: Color, day: Color, daylight: number): Color {
  return [
    Math.round(night[0] + (day[0] - night[0]) * daylight),
    Math.round(night[1] + (day[1] - night[1]) * daylight),
    Math.round(night[2] + (day[2] - night[2]) * daylight),
  ];
}

function linearChannel(byte: number): number {
  const channel = byte / 255;
  return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
}

function luminance([red, green, blue]: Color): number {
  return .2126 * linearChannel(red) + .7152 * linearChannel(green) + .0722 * linearChannel(blue);
}

function contrast(first: number, second: number): number {
  return (Math.max(first, second) + .05) / (Math.min(first, second) + .05);
}

function readableOn(background: Color, dark: Color, light: Color, minimum = 4.5): Color {
  const backgroundLuminance = luminance(background);
  const darkContrast = contrast(backgroundLuminance, luminance(dark));
  const lightContrast = contrast(backgroundLuminance, luminance(light));
  if (Math.max(darkContrast, lightContrast) >= minimum) {
    return darkContrast >= lightContrast ? dark : light;
  }
  // Use black or white during twilight if the tinted colors miss the target.
  return contrast(backgroundLuminance, 0) >= contrast(backgroundLuminance, 1) ? black : white;
}

function hex(color: Color): string {
  return `#${color.map(channel => channel.toString(16).padStart(2, '0')).join('')}`;
}

export function deliveryTheme(daylight: number): string {
  const blend = Number.isFinite(daylight) ? Math.min(1, Math.max(0, daylight)) : 0;
  const sky = mix([9, 30, 38], [218, 233, 213], blend);
  const page = mix([12, 29, 31], [236, 240, 224], blend);
  const surface = mix([21, 43, 41], [255, 253, 250], blend);
  const subtle = mix([31, 59, 53], [243, 239, 234], blend);
  const tokens: [name: string, color: Color][] = [
    ['sky', sky],
    ['sky-ink', readableOn(sky, darkInk, lightInk)],
    ['sky-muted', readableOn(sky, darkMuted, lightMuted)],
    ['accent', readableOn(sky, [19, 102, 67], [129, 231, 174])],
    ['divider', readableOn(sky, [84, 120, 99], [115, 164, 145], 3)],
    ['page', page],
    ['surface', surface],
    ['ink', readableOn(surface, darkInk, lightInk)],
    ['muted', readableOn(surface, darkMuted, lightMuted)],
    ['subtle', subtle],
    ['subtle-ink', readableOn(subtle, darkInk, lightInk)],
    ['border', readableOn(surface, [105, 136, 116], [116, 158, 141], 3)],
  ];
  return tokens.map(([name, color]) => `--mozi-${name}:${hex(color)};`).join('');
}
