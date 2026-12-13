import type { NetClass } from '../engine/types'

/**
 * Net-class colours, keyed on the engine's `nets.classify` class names (engine/src/emsolver/classify.py).
 * Values from the Task 11 ruling; `switching` (no ruling value) takes the mockup's Switching colour. The ruling's
 * ground colour (#8A929C) has no engine class: the classifier files ground nets under `power`.
 */
export const CLASS_COLOURS: Record<NetClass, string> = {
  power: '#E3B341',
  switching: '#E07B39',
  high_speed: '#6CB6FF',
  rf: '#A48BE0',
  analog: '#7EC88A',
  low_speed: '#AEB5BF',
}

export const CLASS_LABELS: Record<NetClass, string> = {
  power: 'Power',
  switching: 'Switching',
  high_speed: 'High-speed',
  rf: 'RF',
  analog: 'Analog',
  low_speed: 'Low-speed',
}
