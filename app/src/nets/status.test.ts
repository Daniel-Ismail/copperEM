import { worstStatus } from './status'

test('worst member status follows Fail > Not signed off > Review class > Not run > Confirm IBIS > Planned > Pass', () => {
  expect(worstStatus(['Pass', 'Planned', 'Confirm IBIS', 'Not run', 'Review class', 'Not signed off', 'Fail'])).toBe('Fail')
  expect(worstStatus(['Pass', 'Planned', 'Confirm IBIS', 'Not run', 'Review class', 'Not signed off'])).toBe('Not signed off')
  expect(worstStatus(['Pass', 'Planned', 'Confirm IBIS', 'Not run', 'Review class'])).toBe('Review class')
  expect(worstStatus(['Pass', 'Planned', 'Confirm IBIS', 'Not run'])).toBe('Not run')
  expect(worstStatus(['Pass', 'Planned', 'Confirm IBIS'])).toBe('Confirm IBIS')
  expect(worstStatus(['Pass', 'Planned'])).toBe('Planned')
  expect(worstStatus(['Pass'])).toBe('Pass')
})
