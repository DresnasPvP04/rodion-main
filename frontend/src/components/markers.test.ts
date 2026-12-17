import { expect, test } from 'vitest'

import { linkMarkers } from './markers'

const link = (text: string) => linkMarkers(text, '#s-')

test('markers become links, alone or grouped', () => {
  expect(link('Règle [S1]. Autre [S2, S3].')).toBe(
    'Règle [S1](#s-S1). Autre [S2](#s-S2)[S3](#s-S3).',
  )
})

test('other brackets are left alone', () => {
  const text = '[lien](https://exemple.test) [1] [SARL] S1'
  expect(link(text)).toBe(text)
})

test('a marker being streamed is hidden until complete', () => {
  expect(link('Règle [')).toBe('Règle ')
  expect(link('Règle [S')).toBe('Règle ')
  expect(link('Règle [S1')).toBe('Règle ')
  expect(link('Voir [SARL')).toBe('Voir [SARL')
})
