// KiCad default colour theme (common/settings/builtin_color_themes.h, gitlab.com/kicad/code/kicad).
export const BOARD_BACKGROUND = '#001023'
export const SILKSCREEN = '#F2EDA1'
const FALLBACK = '#8A929C'

const CU: Record<string, string> = {
  'F.Cu': '#C83434',
  'In1.Cu': '#7FC87F',
  'In2.Cu': '#CE7D2C',
  'In3.Cu': '#4FCBCB',
  'In4.Cu': '#DB628B',
  'In5.Cu': '#A7A5C6',
  'In6.Cu': '#28CCD9',
  'In7.Cu': '#E8B2A7',
  'In8.Cu': '#F2EDA1',
  'In9.Cu': '#8DCB81',
  'In10.Cu': '#ED7C33',
  'In11.Cu': '#5BC3EB',
  'In12.Cu': '#F76F8E',
  'In13.Cu': '#A7A5C6',
  'In14.Cu': '#28CCD9',
  'In15.Cu': '#E8B2A7',
  'In16.Cu': '#F2EDA1',
  'In17.Cu': '#ED7C33',
  'In18.Cu': '#5BC3EB',
  'In19.Cu': '#F76F8E',
  'In20.Cu': '#A7A5C6',
  'In21.Cu': '#28CCD9',
  'In22.Cu': '#E8B2A7',
  'In23.Cu': '#F2EDA1',
  'In24.Cu': '#ED7C33',
  'In25.Cu': '#5BC3EB',
  'In26.Cu': '#F76F8E',
  'In27.Cu': '#A7A5C6',
  'In28.Cu': '#28CCD9',
  'In29.Cu': '#E8B2A7',
  'In30.Cu': '#F2EDA1',
  'B.Cu': '#4D7FC4',
}

export function layerColor(name: string): string {
  if (/silk/i.test(name)) return SILKSCREEN
  return CU[name] ?? FALLBACK
}
