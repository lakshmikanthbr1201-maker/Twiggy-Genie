import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { existsSync, mkdirSync } from 'node:fs';
import { chromium } from 'playwright-core';

const origin = process.env.TWIGGY_WEB_ORIGIN;
assert.ok(origin && new URL(origin).hostname === '127.0.0.1', 'Run against the isolated loopback browser harness.');
const executablePath = process.env.TWIGGY_BROWSER_PATH || [
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe', '/usr/bin/chromium',
].find(existsSync);
const browser = await chromium.launch({ executablePath, headless: true });
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
page.setDefaultTimeout(12000);
const errors = [];
page.on('pageerror', error => errors.push(error.message));
const email = `genie-${randomUUID()}@example.com`;
const password = `T!${randomUUID().slice(0, 6)}`;

async function userOrders(page) {
  return page.evaluate(async () => {
    const token = sessionStorage.getItem('twiggy.genie.session');
    const response = await fetch('/api/orders', { headers: { Authorization: `Bearer ${token}` } });
    if (!response.ok) throw new Error('Orders request failed');
    return (await response.json()).length;
  });
}

async function reportLoad(page, viewport) {
  const timing = await page.evaluate(() => {
    const [navigation] = performance.getEntriesByType('navigation');
    const resources = performance.getEntriesByType('resource');
    return {
      domContentLoadedMs: Math.round(navigation.domContentLoadedEventEnd),
      loadMs: Math.round(navigation.loadEventEnd),
      resourceTransferBytes: resources.reduce((total, entry) => total + entry.transferSize, 0),
    };
  });
  console.log(`Browser ${viewport} load: ${JSON.stringify(timing)}`);
}

try {
  mkdirSync('test-artifacts', { recursive: true });
  await page.goto(origin);
  await page.getByRole('heading', { name: 'Good food starts here.' }).waitFor();
  await reportLoad(page, 'desktop');
  await page.screenshot({ path: 'test-artifacts/desktop.png' });
  await page.getByRole('banner').getByRole('button', { name: 'Sign in' }).click();
  await page.getByRole('button', { name: 'New to Twiggy? Create an account' }).click();
  const registration = page.getByRole('dialog');
  const registrationPassword = registration.getByLabel('Password', { exact: true });
  assert.equal(await registrationPassword.getAttribute('minlength'), '8');
  await registration.getByLabel('First name').fill('Browser');
  await registration.getByLabel('Last name').fill('Tester');
  await registration.getByLabel('Email').fill(email);
  await registrationPassword.pressSequentially('few-7!x');
  await registration.getByLabel('Confirm password').fill('few-7!x');
  await registration.getByRole('button', { name: 'Continue' }).click();
  assert.equal(await registrationPassword.evaluate(input => input.validity.tooShort), true);
  await registrationPassword.fill(password);
  await registration.getByRole('button', { name: 'Already registered? Sign in' }).click();
  await page.getByRole('heading', { name: 'Welcome back' }).waitFor();
  assert.equal(await registrationPassword.inputValue(), '');
  await registration.getByRole('button', { name: 'New to Twiggy? Create an account' }).click();
  await registration.getByLabel('First name').fill('Browser');
  await registration.getByLabel('Last name').fill('Tester');
  await registration.getByLabel('Email').fill(email);
  await registrationPassword.fill(password);
  await registration.getByLabel('Confirm password').fill('Mismatched!');
  await registration.getByRole('button', { name: 'Continue' }).click();
  await registration.getByText('Passwords do not match.').waitFor();
  await registration.getByLabel('Confirm password').fill(password);
  await registration.getByRole('button', { name: 'Continue' }).click();
  await registration.getByLabel('Gender').selectOption('prefer_not_to_say');
  await registration.getByLabel('Allergy information').selectOption('reported');
  await registration.getByLabel('Peanuts', { exact: true }).check();
  await registration.getByLabel('Soy', { exact: true }).check();
  await registration.getByLabel('Preferred cuisines').fill('South Indian');
  await registration.getByRole('button', { name: 'Create account' }).click();
  await page.getByRole('button', { name: /Browser Tester/ }).click();
  assert.equal(await page.getByLabel('First name').inputValue(), 'Browser');
  assert.equal(await page.getByLabel('Gender').inputValue(), 'prefer_not_to_say');
  assert.equal(await page.getByLabel('Peanuts', { exact: true }).isChecked(), true);
  assert.equal(await page.getByLabel('Soy', { exact: true }).isChecked(), true);
  assert.equal(await page.getByLabel('Preferred cuisines').inputValue(), 'South Indian');
  await page.getByLabel('Allergy information').selectOption('no_known');
  await page.getByLabel('City', { exact: true }).fill('Bengaluru');
  await page.getByLabel('Dietary preference').selectOption('veg');
  await page.getByLabel('Budget (₹)').fill('2500');
  await page.getByLabel('Delivery address').fill('7 Market Road');
  const restaurant = await page.evaluate(() => fetch('/api/restaurants/R001').then(response => response.json()));
  await page.getByLabel('Latitude').fill(String(restaurant.lat));
  await page.getByLabel('Longitude').fill(String(restaurant.lng));
  await page.getByRole('button', { name: 'Save profile' }).click();
  await page.getByText('Profile saved.').waitFor();

  const chat = page.getByRole('button', { name: 'Genie chat', exact: true });
  const composer = page.getByRole('textbox', { name: 'Message Genie' });
  await chat.click();
  await page.getByRole('button', { name: 'Something spicy' }).click();
  assert.equal(await composer.inputValue(), 'Find spicy vegetarian food under ₹300.');
  const stream = page.waitForResponse(response => response.url().endsWith('/api/agent/chat'));
  await composer.press('Enter');
  const streamedResponse = await stream;
  assert.match(streamedResponse.headers()['content-type'], /text\/event-stream/);
  const wire = await streamedResponse.text();
  assert.match(wire, /event: tool_result/u);
  assert.match(wire, /event: delta/u);
  await page.getByRole('region', { name: 'Conversation' }).getByText(/\bD\d{4}\b/u).waitFor();
  await page.getByText('Checking menu availability', { exact: true }).waitFor();
  assert.equal(await page.getByText('Input parameters').count(), 0);
  await page.getByRole('region', { name: 'Chat history' }).getByRole('button').first().click();
  await page.getByRole('region', { name: 'Conversation' }).getByText(/\bD\d{4}\b/u).waitFor();

  await composer.fill('Find restaurants in Bengaluru and compare their ratings.');
  await page.getByRole('button', { name: 'Send message', exact: true }).click();
  await page.getByText('Working on your request…').waitFor();
  await page.locator('.chat-row.assistant').last().getByText(/\(R\d{3}\)/u).waitFor();
  await page.getByText('Searching restaurants', { exact: true }).waitFor();
  await page.locator('.chat-row.assistant').last().getByRole('img', { name: 'Illustrative restaurant interior' }).first().waitFor();
  await page.screenshot({ path: 'test-artifacts/genie-tools.png', fullPage: true });
  await composer.fill('Which city did I ask for?');
  await page.getByRole('button', { name: 'Send message', exact: true }).click();
  await page.getByText('You asked for Bengaluru.', { exact: true }).waitFor();
  for (const [prompt, message] of [
    ['Show the menu during a provider outage.', /model is temporarily unavailable/],
    ['Show the menu during provider throttling.', /Genie is busy right now/],
  ]) {
    await composer.fill(prompt);
    await page.getByRole('button', { name: 'Send message', exact: true }).click();
    await page.getByRole('alert').filter({ hasText: message }).waitFor();
  }
  await composer.fill('Give me dosa below 200.');
  await page.getByRole('button', { name: 'Send message', exact: true }).click();
  const dosaCards = page.locator('.chat-row.assistant').last().locator('.catalog-card');
  await dosaCards.first().getByRole('img', { name: /Illustrative photo for .*dosa/i }).waitFor();
  assert.ok((await dosaCards.allTextContents()).every(card => Number(card.match(/₹(\d+)/u)?.[1]) <= 200));
  await composer.fill('Show me pizza below ₹300.');
  await page.getByRole('button', { name: 'Send message', exact: true }).click();
  await page.locator('.chat-row.assistant').last().getByText(/couldn't find/u).waitFor();

  await page.getByRole('button', { name: 'Explore', exact: true }).click();
  await page.getByLabel('City', { exact: true }).fill('Pune');
  const locationSearch = page.waitForResponse(response => response.url().includes('/api/restaurants?'));
  await page.getByRole('button', { name: 'Search catalog' }).click();
  const locationRows = await (await locationSearch).json();
  assert.ok(locationRows.length && locationRows.every(row => row.city === 'Pune'));
  await page.getByText(/· Pune/u).first().waitFor();

  await page.getByRole('button', { name: /Browser Tester/ }).click();
  await page.getByLabel('Budget (₹)').fill('1');
  await page.getByRole('button', { name: 'Save profile' }).click();
  await page.getByText('Profile saved.').waitFor();
  await page.getByRole('button', { name: 'Explore', exact: true }).click();
  await page.getByText(/within your ₹1 profile budget/).waitFor();
  await page.getByRole('button', { name: 'Search catalog' }).click();
  await page.getByText('No matches. Try different catalog filters.').waitFor();
  await page.getByRole('button', { name: /Browser Tester/ }).click();
  await page.getByLabel('Budget (₹)').fill('2500');
  await page.getByRole('button', { name: 'Save profile' }).click();
  await page.getByText('Profile saved.').waitFor();
  await page.getByRole('button', { name: 'Explore', exact: true }).click();
  await page.getByLabel('Search for').selectOption('dishes');
  await page.getByLabel('Diet filter').selectOption('veg');
  await page.getByLabel('Maximum price (₹)').fill('300');
  const filteredDishes = page.waitForResponse(response => response.url().includes('/api/dishes?'));
  await page.getByRole('button', { name: 'Search catalog' }).click();
  const dishRows = await (await filteredDishes).json();
  assert.ok(dishRows.length && dishRows.every(row => row.veg_type === 'veg' && Number(row.price) <= 300));
  await page.locator('.catalog-card').first().getByText('Dish details').click();
  await page.locator('.catalog-card').first().getByText(/Spice level/).waitFor();
  const checkoutBounds = await page.getByRole('button', { name: 'Review checkout' }).boundingBox();
  assert.ok(checkoutBounds && checkoutBounds.y + checkoutBounds.height <= page.viewportSize().height);
  await page.screenshot({ path: 'test-artifacts/catalog-details.png' });
  await page.getByLabel('Maximum price (₹)').clear();
  await page.getByLabel('Dish name').fill('Mysore Masala Dosa');
  await page.getByRole('button', { name: 'Search catalog' }).click();
  await page.getByRole('heading', { name: 'Mysore Masala Dosa', exact: true }).waitFor();
  await page.getByLabel('Search for').selectOption('restaurants');
  assert.equal(await page.getByLabel('Restaurant name').inputValue(), '');
  await page.getByLabel('Restaurant name').fill(restaurant.name);
  await page.getByRole('button', { name: 'Search catalog' }).click();
  await page.getByRole('button', { name: 'Menu', exact: true }).click();
  await page.getByRole('heading', { name: `${restaurant.name} menu` }).waitFor();
  await page.locator('.catalog-card').filter({ has: page.getByRole('heading', { name: 'Mysore Masala Dosa', exact: true }) }).getByRole('button', { name: 'Add' }).click();
  const cart = page.getByRole('complementary', { name: 'Shopping cart' });
  await cart.getByText('1 item', { exact: true }).waitFor();
  await cart.getByRole('button', { name: 'Increase Mysore Masala Dosa quantity' }).click();
  await cart.getByText('2 items', { exact: true }).waitFor();
  await cart.getByRole('button', { name: 'Decrease Mysore Masala Dosa quantity' }).click();
  await cart.getByText('1 item', { exact: true }).waitFor();
  await cart.getByRole('button', { name: 'Remove Mysore Masala Dosa' }).click();
  await cart.getByText('0 items', { exact: true }).waitFor();
  await page.locator('.catalog-card').filter({ has: page.getByRole('heading', { name: 'Mysore Masala Dosa', exact: true }) }).getByRole('button', { name: 'Add' }).click();
  await cart.getByText('1 item', { exact: true }).waitFor();
  await cart.getByRole('button', { name: 'Clear cart', exact: true }).click();
  await cart.getByText('0 items', { exact: true }).waitFor();

  await page.getByRole('button', { name: 'New chat', exact: true }).click();
  await composer.fill('Add 6 D0001 from R001');
  await page.getByRole('button', { name: 'Send message', exact: true }).click();
  await cart.getByText('6 items', { exact: true }).waitFor();
  await cart.getByRole('button', { name: 'Increase Mysore Masala Dosa quantity' }).click();
  await cart.getByText('7 items', { exact: true }).waitFor();
  await cart.getByRole('button', { name: 'Increase Mysore Masala Dosa quantity' }).click();
  await page.getByRole('alert').filter({ hasText: 'This change would exceed your cart budget.' }).waitFor();
  await cart.getByText('7 items', { exact: true }).waitFor();
  await cart.getByRole('button', { name: 'Decrease Mysore Masala Dosa quantity' }).click();
  await cart.getByText('6 items', { exact: true }).waitFor();
  await cart.getByRole('button', { name: 'Review checkout' }).click();
  const review = page.getByRole('dialog');
  await review.getByText('7 Market Road', { exact: true }).waitFor();
  await review.getByText('10 minutes', { exact: true }).waitFor();
  await review.getByText('₹2,058', { exact: true }).last().waitFor();
  await page.screenshot({ path: 'test-artifacts/checkout-preview.png' });
  assert.equal(await userOrders(page), 0);
  await review.getByRole('button', { name: 'Approve quote', exact: true }).click();
  await review.getByRole('button', { name: 'Confirm again and place order' }).waitFor();
  assert.equal(await userOrders(page), 0);
  await review.getByRole('button', { name: 'Confirm again and place order' }).click();
  await page.getByText('Order placed. You can track it in Orders.').waitFor();
  await page.getByRole('region', { name: 'Live order status' }).getByText(/Payment not collected/).waitFor();
  await page.getByRole('region', { name: 'Chat history' }).getByRole('button').first().click();
  await page.getByRole('region', { name: 'Live order status' }).getByText(/Payment not collected/).waitFor();
  assert.equal(await userOrders(page), 1);
  await cart.getByText('0 items', { exact: true }).waitFor();
  await page.getByRole('button', { name: 'Track order', exact: true }).click();
  await page.getByRole('region', { name: 'Order tracking' }).getByText('placed', { exact: true }).first().waitFor();
  await page.reload();
  await page.getByRole('button', { name: /Browser Tester/ }).waitFor();
  await page.getByRole('button', { name: 'Sign out', exact: true }).click();
  await page.getByText('You are signed out.', { exact: false }).waitFor();
  assert.equal(await page.evaluate(() => sessionStorage.getItem('twiggy.genie.session')), null);
  await page.getByRole('banner').getByRole('button', { name: 'Sign in' }).click();
  const login = page.getByRole('dialog');
  const signIn = login.getByRole('button', { name: 'Sign in', exact: true });
  await login.getByLabel('Email').fill(email);
  assert.equal(await login.getByLabel('Password').getAttribute('minlength'), '1');
  await login.getByLabel('Password').fill('wrong');
  await signIn.click();
  await login.getByRole('alert').filter({ hasText: 'Invalid email or password.' }).waitFor();
  assert.equal(await page.evaluate(() => sessionStorage.getItem('twiggy.genie.session')), null);
  await login.getByLabel('Password').fill(password);
  await signIn.click();
  await page.getByRole('button', { name: /Browser Tester/ }).waitFor();
  await page.getByRole('button', { name: 'Clear chat history' }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Delete conversations' }).click();
  await page.getByText('Chat history cleared.').waitFor();
  assert.equal(await userOrders(page), 1);
  await page.evaluate(() => sessionStorage.setItem('twiggy.genie.session', 'invalid-test-token'));
  await page.reload();
  await page.getByText('You are signed out.', { exact: false }).waitFor();
  assert.equal(await page.evaluate(() => sessionStorage.getItem('twiggy.genie.session')), null);

  await page.getByRole('banner').getByRole('button', { name: 'Sign in' }).click();
  await page.getByRole('button', { name: 'New to Twiggy? Create an account' }).click();
  const shopperRegistration = page.getByRole('dialog');
  await shopperRegistration.getByLabel('First name').fill('Chat');
  await shopperRegistration.getByLabel('Last name').fill('Shopper');
  await shopperRegistration.getByLabel('Email').fill(`shopper-${randomUUID()}@example.com`);
  await shopperRegistration.getByLabel('Password', { exact: true }).fill(password);
  await shopperRegistration.getByLabel('Confirm password').fill(password);
  await shopperRegistration.getByRole('button', { name: 'Continue' }).click();
  await shopperRegistration.getByRole('button', { name: 'Skip preferences' }).click();
  await page.getByRole('button', { name: /Chat Shopper/ }).waitFor();
  const conversationRegion = page.getByRole('region', { name: 'Conversation' });
  async function chatMessage(text) {
    await composer.fill(text);
    await page.getByRole('button', { name: 'Send message', exact: true }).click();
  }
  await chatMessage("I don't have any allergens.");
  await conversationRegion.getByText(/Saved your no-known-food-allergies preference/).waitFor();
  await chatMessage('idli');
  await conversationRegion.locator('.catalog-card').filter({ hasText: /idli/i }).first().waitFor();
  await page.getByRole('button', { name: /Chat Shopper/ }).click();
  assert.equal(await page.getByLabel('Allergy information').inputValue(), 'no_known');
  await page.getByRole('button', { name: 'Genie chat', exact: true }).click();
  await chatMessage('Recommend popular food.');
  await conversationRegion.getByText(/Rated [0-9.]+\/5 in the catalog\./).first().waitFor();
  await conversationRegion.getByText(/The catalog has no popularity or review counts/).waitFor();
  await chatMessage('Show me chicken biryani.');
  const resultCard = conversationRegion.locator('.catalog-card').filter({ hasText: /chicken biryani/i }).first();
  await resultCard.getByText('Available to order', { exact: true }).waitFor();
  const photo = resultCard.getByRole('img', { name: /Illustrative photo for .*chicken biryani/i });
  await photo.scrollIntoViewIfNeeded();
  await page.waitForFunction(() => document.querySelector('.photo-chicken-biryani img')?.naturalWidth > 0);
  await photo.dispatchEvent('error');
  await resultCard.getByLabel('No illustration available').waitFor();
  assert.equal(await conversationRegion.getByRole('form', { name: 'Delivery details' }).count(), 0);
  const firstResult = await resultCard.innerText();
  await conversationRegion.getByRole('button', { name: 'Show more food options' }).click();
  await page.waitForFunction(previous => {
    const firstCard = document.querySelector('.messages .catalog-card');
    return firstCard && firstCard.innerText !== previous;
  }, firstResult);
  await resultCard.getByRole('spinbutton').fill('2');
  await resultCard.getByRole('button', { name: 'Add to cart' }).click();
  await cart.getByText('2 items', { exact: true }).waitFor();
  await chatMessage('No, just add it to the cart.');
  await cart.getByText('3 items', { exact: true }).waitFor();
  await chatMessage('Make it two.');
  await cart.getByText('2 items', { exact: true }).waitFor();
  await chatMessage('Show my order');
  await conversationRegion.getByText('Your cart has 2 items.', { exact: true }).waitFor();
  await chatMessage('Confirm my order');
  const delivery = conversationRegion.getByRole('form', { name: 'Delivery details' });
  await delivery.getByLabel('Delivery address').fill('25 Test Lane');
  const deliveryCity = await delivery.getByLabel('Delivery city').getAttribute('placeholder');
  assert.ok(deliveryCity);
  await delivery.getByLabel('Delivery city').fill(deliveryCity);
  await delivery.getByRole('button', { name: 'Save and review order' }).click();
  await conversationRegion.getByRole('heading', { name: 'Your order summary' }).waitFor();
  assert.equal(await userOrders(page), 0);
  await conversationRegion.getByRole('button', { name: 'No', exact: true }).click();
  await conversationRegion.getByText('Your order was not placed. Your cart is intact.', { exact: true }).waitFor();
  assert.equal(await userOrders(page), 0);
  await cart.getByText('2 items', { exact: true }).waitFor();
  await chatMessage('Confirm my order');
  await conversationRegion.getByRole('button', { name: 'Yes', exact: true }).waitFor();
  await chatMessage('Yes');
  await conversationRegion.getByText(/Order placed\. Your order ID is /).waitFor();
  assert.equal(await userOrders(page), 1);
  await cart.getByText('0 items', { exact: true }).waitFor();

  const liveStatus = conversationRegion.getByRole('region', { name: 'Live order status' });
  await liveStatus.getByText('placed', { exact: true }).waitFor();
  const journey = liveStatus.getByRole('list', { name: 'Order journey' });
  assert.equal(await journey.getByRole('listitem').count(), 11);
  await journey.locator('[data-state="complete"]').getByText('Order placed', { exact: true }).waitFor();
  await journey.locator('[aria-current="step"]').getByText('Order confirmed', { exact: true }).waitFor();
  await journey.locator('[data-state="upcoming"]').getByText('Delivered', { exact: true }).waitFor();
  await liveStatus.getByText(/25 Test Lane/u).waitFor();
  await liveStatus.getByText('Delivery time will be updated when available.', { exact: true }).waitFor();
  const orderId = (await liveStatus.getByText(/^Order [0-9a-f-]+$/u).innerText()).slice('Order '.length);
  const cancelStatus = await page.evaluate(async id => {
    const token = sessionStorage.getItem('twiggy.genie.session');
    return (await fetch(`/api/orders/${id}/cancel`, { method: 'POST',
      headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
      body: JSON.stringify({ reason: 'Verify the saved status reaches the chat.' }),
    })).status;
  }, orderId);
  assert.equal(cancelStatus, 200);
  await liveStatus.getByText('cancelled', { exact: true }).waitFor();
  await journey.locator('[data-state="exception"]').getByText('Order cancelled', { exact: true }).waitFor();
  await liveStatus.getByRole('status').getByText('Order cancelled', { exact: true }).waitFor();
  await page.getByRole('button', { name: 'New chat', exact: true }).click();
  assert.equal(await liveStatus.count(), 0);
  await page.getByRole('region', { name: 'Chat history' }).getByRole('button').first().click();
  await liveStatus.getByText('cancelled', { exact: true }).waitFor();
  await page.getByRole('button', { name: 'New chat', exact: true }).click();
  await chatMessage('Where is my order?');
  await liveStatus.getByText(`Order ${orderId}`, { exact: true }).waitFor();
  await journey.locator('[data-state="exception"]').getByText('Order cancelled', { exact: true }).waitFor();

  const mobile = await browser.newPage({ viewport: { width: 390, height: 844 }, isMobile: true, deviceScaleFactor: 1, hasTouch: true });
  await mobile.goto(origin);
  await mobile.getByRole('heading', { name: 'Good food starts here.' }).waitFor();
  await reportLoad(mobile, 'mobile');
  assert.equal(await mobile.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), true);
  await mobile.screenshot({ path: 'test-artifacts/mobile.png', fullPage: true });
  await mobile.getByRole('banner').getByRole('button', { name: 'Sign in' }).click();
  await mobile.getByRole('button', { name: 'New to Twiggy? Create an account' }).click();
  const mobileRegistration = mobile.getByRole('dialog', { name: 'Create your account' });
  await mobileRegistration.getByLabel('First name').waitFor();
  assert.equal(await mobileRegistration.evaluate(dialog => dialog.scrollWidth <= dialog.clientWidth), true);
  await mobileRegistration.getByRole('button', { name: 'Close dialog' }).click();
  await mobile.getByRole('button', { name: 'Open navigation' }).click();
  await mobile.getByRole('button', { name: 'Explore', exact: true }).click();
  await mobile.getByRole('heading', { name: 'Explore food' }).waitFor();
  assert.deepEqual(errors, []);
  console.log('Browser workflow verified on desktop and mobile.');
} catch (error) {
  console.error('Browser errors:', errors);
  await page.screenshot({ path: 'test-artifacts/failure.png', timeout: 2000 }).catch(() => undefined);
  const text = await page.locator('main').innerText({ timeout: 1000 }).catch(() => 'Main view unavailable');
  console.error('Visible content at failure:', text.slice(0, 900));
  throw error;
} finally {
  await browser.close();
}
