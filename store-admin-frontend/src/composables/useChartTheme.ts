import { computed } from 'vue'
import { usePreferenceStore } from '@/stores/preference'

// `series` are categorical colours in a fixed order, checked for colour-blind
// separation in both modes — the order is part of that, don't shuffle it.
const palettes = {
  light: {
    accent: '#0071e3',
    accentSoft: 'rgba(0, 113, 227, 0.08)',
    success: '#1ea672',
    danger: '#e0393e',
    textPrimary: '#1d1d1f',
    textSecondary: '#6e6e73',
    textTertiary: '#98989d',
    border: 'rgba(0, 0, 0, 0.07)',
    axisLine: 'rgba(0, 0, 0, 0.07)',
    surface: '#ffffff',
    teal: '#0d9488',
    slate: '#94a3b8',
    series: ['#257de0', '#f47230', '#00b894', '#f2a600', '#ee7fac', '#008a17', '#6a4ce2', '#ec4647'],
    seriesOther: '#b4b4ba',
  },
  dark: {
    accent: '#0a84ff',
    accentSoft: 'rgba(10, 132, 255, 0.16)',
    success: '#30d158',
    danger: '#ff453a',
    textPrimary: '#f5f5f7',
    textSecondary: '#98989d',
    textTertiary: '#6e6e73',
    border: 'rgba(255, 255, 255, 0.1)',
    axisLine: 'rgba(255, 255, 255, 0.1)',
    surface: '#1c1c1e',
    teal: '#2dd4bf',
    slate: '#64748b',
    series: ['#338ced', '#e76624', '#00a888', '#d28e05', '#e24d8b', '#0aac23', '#9887ef', '#eb6263'],
    seriesOther: '#7c7c82',
  },
}

export function useChartTheme() {
  const preference = usePreferenceStore()
  return computed(() => palettes[preference.theme])
}
