import { mark3d, marks3d } from './perf'

beforeEach(() => performance.clearMarks())

test('each 3D view mark keeps only its latest entry, with its detail', () => {
  mark3d('request')
  mark3d('build', { triangles: 10 })
  mark3d('build', { triangles: 20 })
  const m = marks3d()
  expect(Object.keys(m).sort()).toEqual(['build', 'request'])
  expect(performance.getEntriesByName('view3d:build')).toHaveLength(1)
  expect(m.build!.detail).toEqual({ triangles: 20 })
  expect(m.build!.at).toBeGreaterThanOrEqual(m.request!.at)
})
