import type { LinkSlice } from './types'

/** The link state as the status bar and About dialog word it (after `KiCad link: `). */
export function linkText(l: Pick<LinkSlice, 'state' | 'kicadVersion' | 'board'>): string {
  switch (l.state) {
    case 'off': return 'off'
    case 'connecting': return 'connecting…'
    case 'lost': return 'lost'
    case 'unsupported': return l.kicadVersion ? `KiCad ${l.kicadVersion} not supported` : 'KiCad not supported'
    case 'other-board': return `other board open (${l.board?.name || 'unsaved board'})`
    case 'linked': {
      const v = `KiCad ${l.kicadVersion ?? ''}`.trim()
      return l.board ? `${v} · ${l.board.name || 'unsaved board'}` : v
    }
  }
}
