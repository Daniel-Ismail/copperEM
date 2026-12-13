import { render, screen } from '@testing-library/react'
import { COLORMAPS } from '../colormaps'
import { Legend } from './Legend'

const ticks = [{ t: 0, label: '0.263' }, { t: 0.5, label: '21' }, { t: 1, label: '34.3' }]

test('the budget mark: a line on the colour bar at its t, labelled with the budget', () => {
  render(<Legend title="Drop [mV]" lut={COLORMAPS.turbo} ticks={ticks} caption="percentile" stale={false} height={200}
    mark={{ t: 0.75, label: '25.5 mV budget' }} />)
  const mark = screen.getByTestId('legend-mark')
  expect(mark.textContent).toBe('25.5 mV budget')
  expect(mark.getAttribute('aria-label')).toBe('25.5 mV budget')
  const line = screen.getByTestId('legend-mark-line')
  expect(line.style.top).toContain('25%') // t = 0.75 from the bottom
})

test('no mark without a budget', () => {
  render(<Legend title="|J| [A/mm]" lut={COLORMAPS.turbo} ticks={ticks} caption="linear" stale={false} height={200} />)
  expect(screen.queryByTestId('legend-mark')).toBeNull()
  expect(screen.queryByTestId('legend-mark-line')).toBeNull()
})

test('tick labels that would collide with the budget label are left out', () => {
  render(<Legend title="Drop [mV]" lut={COLORMAPS.turbo} ticks={[...ticks, { t: 0.74, label: '30' }]} caption="percentile"
    stale={false} height={200} mark={{ t: 0.75, label: '25.5 mV budget' }} />)
  expect(screen.queryByText('30')).toBeNull()
  expect(screen.getByText('21')).toBeTruthy()
})
