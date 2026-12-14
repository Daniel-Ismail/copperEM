import { layerColor } from './layers'

test('KiCad default colours', () => {
  expect(layerColor('F.Cu')).toBe('#C83434'); expect(layerColor('In1.Cu')).toBe('#7FC87F')
  expect(layerColor('In2.Cu')).toBe('#CE7D2C'); expect(layerColor('B.Cu')).toBe('#4D7FC4')
})
test('layerColor covers In3..In30', () => {
  for (let i = 3; i <= 30; i++) expect(layerColor(`In${i}.Cu`)).toMatch(/^#[0-9A-F]{6}$/)
})
test('unknown copper layers fall back to muted grey', () => {
  expect(layerColor('In31.Cu')).toBe('#8A929C')
})
test('In3..In6 are the KiCad default theme values (builtin_color_themes.h)', () => {
  expect([3, 4, 5, 6].map((i) => layerColor(`In${i}.Cu`))).toEqual(['#4FCBCB', '#DB628B', '#A7A5C6', '#28CCD9'])
})
