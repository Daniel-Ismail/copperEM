/** What a field is, what to enter, and an example: the text behind each hint button. */
export interface HintText { title: string; what: string; enter: string; example?: string }

/** One text per field, shared by Analysis setup and the guided window, so both explain a term the same way. */
export const HINTS = {
  rail: { title: 'Rail', what: 'One supply net of the board, analysed on its own.', enter: 'Choose the rail to show, or Add rail… for another supply.', example: '+3V3, +5V and +VIN are three rails' },
  net: { title: 'Net', what: 'The copper that carries this supply, by its name in KiCad.', enter: 'Choose the supply net. Only nets of class power are listed; change a class in the Net classification tab.', example: '+3V3' },
  voltage: { title: 'Voltage', what: 'The nominal voltage of this supply.', enter: 'The regulator’s set output, or the input voltage at the connector.', example: '3.3 for a +3V3 rail' },
  source: { title: 'Source', what: 'The part that feeds this net: current enters the copper at its pads.', enter: 'The reference of the output inductor, the regulator or the input connector. It cannot also be a sink.', example: 'J1 for +VIN, L1 for a buck converter output' },
  sinks: { title: 'Sinks (loads)', what: 'The parts that draw current from this net.', enter: 'The reference and maximum supply current of each part, from its datasheet (ICC or IDD). For a regulator input: output voltage × output current ÷ (input voltage × efficiency). A part left out counts as 0 A, which makes the result look better than the real board.', example: 'U1 at 0.5 A' },
  budget: { title: 'DC drop budget', what: 'The largest DC voltage drop you accept between the source and any sink.', enter: 'Percent of the voltage. Take the chip’s supply tolerance and leave room for regulator error and ripple.', example: '3 % of 3.3 V = 99 mV' },
  ripple: { title: 'Ripple', what: 'The voltage change you accept when the load current changes quickly.', enter: 'Percent of the voltage. It sets the impedance target: Z_target = voltage × ripple ÷ load step.', example: '3 % of 3.3 V = 99 mV' },
  load: { title: 'Load step', what: 'The largest sudden change of the load current.', enter: 'Amps. Half of the total sink current is used until you enter your own value.', example: '0.5 when a chip jumps from 0.2 A to 0.7 A' },
  fmax: { title: 'f_max', what: 'The highest frequency at which the impedance must stay below the target.', enter: 'Megahertz. Above some tens of MHz the capacitors inside the chip usually take over; 100 MHz is a cautious start.', example: '100' },
  temp: { title: 'Temperature', what: 'The temperature of the copper. Warm copper has more resistance, about 0.4 % per °C.', enter: 'The copper temperature you expect in use, not the room temperature.', example: '60 in a warm enclosure' },
  port: { title: 'Impedance port', what: 'The part at which the supply impedance is computed: the supply as that chip sees it. Keysight ADS calls it a port too.', enter: 'The reference of the chip with the largest or fastest current changes, usually the processor or FPGA. Not the source.', example: 'U1' },
  refNet: { title: 'Return net', what: 'The net that carries the current back to the source.', enter: 'The ground net the sinks connect to.', example: 'GND' },
} satisfies Record<string, HintText>
export type HintKey = keyof typeof HINTS
