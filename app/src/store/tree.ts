import type { PowerTree, Rail } from '../engine/types'

/** Every power net of the tree, a feeder's before those it feeds (as the engine's `PowerTree.nets`). */
export function treeNets(t: PowerTree): string[] {
  const out = [t.supply.net], seen = new Set(out)
  for (const net of out) {
    for (const [a, b] of [...t.converters.map((c) => [c.in_net, c.out_net]), ...t.links.map((k) => [k.from_net, k.to_net])]) {
      if (a === net && !seen.has(b)) { out.push(b); seen.add(b) }
    }
  }
  return out
}

export const onTree = (t: PowerTree | undefined, net: string | undefined): boolean => !!t && !!net && treeNets(t).includes(net)

/**
 * The rails a tree run is given: every rail with a load. One that is not on the tree is not solved, but its current runs
 * through the same ground, so the engine holds the sign-off until it is in the tree or ignored.
 */
export const loadedRails = (rails: Rail[]): Rail[] => rails.filter((r) => r.net !== '' && r.sinks.length > 0)

/** Rail settings the DC solve does not read: an edit of these alone leaves the other rails of the tree current. */
const PDN_ONLY = new Set<string>(['ripple_pct', 'load_step_a', 'fmax_hz', 'port', 'vrm', 'decap', 'computed_mount_l', 'plane_model'])
export const touchesDc = (patch: Partial<Rail>): boolean => Object.keys(patch).some((k) => !PDN_ONLY.has(k))
