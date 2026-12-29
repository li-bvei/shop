import assert from 'node:assert/strict'
import { describe, it } from 'node:test'
import { baseCompile } from '@intlify/message-compiler'
import zh from '../src/i18n/locales/zh.ts'
import ja from '../src/i18n/locales/ja.ts'

function flatten(obj: Record<string, unknown>, prefix = ''): [string, string][] {
  const out: [string, string][] = []
  for (const [k, v] of Object.entries(obj)) {
    const key = prefix ? `${prefix}.${k}` : k
    if (v && typeof v === 'object' && !Array.isArray(v)) {
      out.push(...flatten(v as Record<string, unknown>, key))
    } else if (typeof v === 'string') {
      out.push([key, v])
    }
  }
  return out
}

describe('i18n message compiler parity & syntax', () => {
  for (const [name, locale] of [['zh', zh], ['ja', ja]] as const) {
    it(`compiles every message in ${name}.ts with zero syntax errors`, () => {
      const entries = flatten(locale as unknown as Record<string, unknown>)
      assert.ok(entries.length > 1000, `${name} should have >1000 messages`)
      const errors: string[] = []
      for (const [key, msg] of entries) {
        const res = baseCompile(msg, {
          onError(err) {
            errors.push(`${key}: ${err.message} (${JSON.stringify(msg)})`)
          },
        })
        if (!res.code) errors.push(`${key}: empty compiled output`)
      }
      assert.deepEqual(errors, [], `i18n compile errors in ${name}.ts:\n${errors.join('\n')}`)
    })
  }

  it('zh.ts and ja.ts define the exact same set of keys', () => {
    const zhKeys = new Set(flatten(zh as unknown as Record<string, unknown>).map(([k]) => k))
    const jaKeys = new Set(flatten(ja as unknown as Record<string, unknown>).map(([k]) => k))
    assert.deepEqual([...zhKeys].filter((k) => !jaKeys.has(k)), [], 'Keys in zh but not ja')
    assert.deepEqual([...jaKeys].filter((k) => !zhKeys.has(k)), [], 'Keys in ja but not zh')
  })
})
