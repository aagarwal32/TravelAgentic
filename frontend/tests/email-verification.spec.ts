import { expect, test } from '@playwright/test'

test.beforeEach(async ({ page }) => {
  await page.route('**/api/auth/me', route => route.fulfill({ status: 401 }))
  await page.route('**/api/auth/config', route => route.fulfill({ json: { google_client_id: null } }))
})

test('signup waits for email and verification requires an explicit submit', async ({ page }) => {
  let logins = 0
  let verified = 0
  await page.route('**/api/auth/session', route => { logins++; return route.fulfill({ status: 403 }) })
  await page.route('**/api/auth/register', route => route.fulfill({ status: 201, json: {} }))
  await page.goto('/login')
  await page.getByRole('tab', { name: 'Create account' }).click()
  await page.getByLabel('Username', { exact: true }).fill('traveler')
  await page.getByLabel('Email', { exact: true }).fill('traveler@example.org')
  await page.getByLabel(/^Password/).fill('signup-password')
  await page.getByRole('button', { name: 'Create account' }).click()
  await expect(page.getByRole('heading', { name: 'Check your email' })).toBeVisible()
  expect(logins).toBe(0)

  await page.route('**/api/auth/verify-email', route => {
    expect(route.request().postDataJSON()).toEqual({ token: '1.mail-secret', password: 'signup-password' })
    verified++
    return route.fulfill({ status: 204 })
  })
  await page.goto('/verify-email#token=1.mail-secret')
  await page.getByLabel('Signup password').fill('signup-password')
  expect(verified).toBe(0)
  await page.getByRole('button', { name: 'Verify email' }).click()
  await expect(page.getByRole('status')).toContainText('Email verified')
  expect(verified).toBe(1)
})

test('forgot password leads to a generic receipt and a usable reset page', async ({ page }) => {
  await page.route('**/api/auth/forgot-password', route => route.fulfill({ status: 202 }))
  await page.goto('/login')
  await page.getByRole('link', { name: 'Forgot password?' }).click()
  await page.getByLabel('Email', { exact: true }).fill('traveler@example.org')
  await page.getByRole('button', { name: 'Send reset link' }).click()
  await expect(page.getByRole('status')).toContainText('If')
  await page.route('**/api/auth/reset-password', route => {
    expect(route.request().postDataJSON()).toEqual({ token: '1.reset-secret', password: 'replacement-pass' })
    return route.fulfill({ status: 204 })
  })
  await page.goto('/reset-password#token=1.reset-secret')
  await page.getByLabel('New password').fill('replacement-pass')
  await page.getByRole('button', { name: 'Reset password' }).click()
  await expect(page.getByRole('status')).toContainText('Password updated')
})
