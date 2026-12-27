import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { ArrowDown, ArrowRight, ArrowUpRight, Bike, Check, ChevronDown, CircleAlert, CircleHelp, Clock3, Flame, Leaf, Minus,
  Plus, Search, ShoppingBag, Sparkles, Trash2, Utensils, X } from 'lucide-react';
import type { Cart, Dish, FoodProfile, Message, Order, Pending, Profile, Quote, Restaurant, Trace, makeApi } from './api';
import { readEvents } from './protocol';
import { journeyLabel, orderTimeline, terminalStatuses } from './tracking';

export const money = (value: string | number) => new Intl.NumberFormat('en-IN', {
  style: 'currency', currency: 'INR', minimumFractionDigits: 0, maximumFractionDigits: 2,
}).format(Number(value));
export const dateTime = (value: string) => new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(value));
export const statusLabel = (value: string) => value.replaceAll('_', ' ');

const starters = [
  { title: 'Something spicy', prompt: 'Find spicy vegetarian food under ₹300.', icon: Flame, color: 'peach' },
  { title: 'Vegetarian options', prompt: 'Show me vegetarian dishes near me.', icon: Leaf, color: 'sage' },
  { title: 'Dinner on a budget', prompt: 'Find dinner under ₹500.', icon: Utensils, color: 'gold' },
  { title: 'Track my order', prompt: 'Show me my orders.', icon: Bike, color: 'lilac' },
];

export function Welcome({ onPrompt, onOrders }: { onPrompt: (value: string) => void; onOrders: () => void }) {
  return <>
    <section className="hero" aria-labelledby="hero-title">
      <div className="hero-copy">
        <span className="hero-kicker"><Sparkles size={14} /> YOUR FOOD ORDERING ASSISTANT</span>
        <h1 id="hero-title">Good food<br />starts here.</h1>
        <p>Tell Genie what you’re craving. Discover dishes, build your cart, and order in one conversation.</p>
      </div>
    </section>
    <section className="starters" aria-labelledby="starter-title">
      <h2 id="starter-title">What sounds good?</h2>
      <div className="starter-grid">
        {starters.map(({ title, prompt, icon: Icon, color }, index) => <button type="button" key={title} className="starter"
          onClick={() => index === 3 ? onOrders() : onPrompt(prompt)}><span className={`letter-icon ${color}`}><Icon size={19} /></span>
          <span>{title}</span><ArrowUpRight size={16} className="starter-arrow" /></button>)}
      </div>
    </section>
  </>;
}

function summary(row: Trace) {
  const result = row.result;
  if (row.status === 'error') return 'This step did not complete.';
  if (Array.isArray(result?.restaurants) && !Array.isArray(result?.items)) return `${result.restaurants.length} restaurant result(s)`;
  if (Array.isArray(result?.dishes)) return `${result.dishes.length} dish result(s)`;
  if (typeof result?.item_count === 'number') return `${result.item_count} cart item(s)`;
  if (typeof result?.total_payable === 'string') return `Total ${money(result.total_payable)}`;
  if (typeof result?.status === 'string') return statusLabel(result.status);
  return row.status === 'ok' ? 'Completed' : 'Running…';
}

const activity: Record<string, string> = {
  search_restaurants: 'Searching restaurants', search_dishes: 'Searching the food catalogue',
  get_menu: 'Checking menu availability', recommend_dishes: 'Preparing recommendations',
  add_to_cart: 'Updating your cart', cart_api: 'Updating your cart', view_cart: 'Checking your cart',
  preview_order: 'Validating items and preparing your quote', place_order: 'Placing your order',
  track_order: 'Checking order status', cancel_order: 'Cancelling your order', verify_order_receipt: 'Verifying the saved order receipt',
};

export function ToolTrace({ traces }: { traces: Trace[] }) {
  return <details className="trace" open><summary><span><Sparkles size={15} /> Tool activity <em>{traces.length}</em></span><ChevronDown size={16} /></summary>
    <ul>{traces.map((row, i) => <li key={`${row.tool}-${i}`}><div className="between"><strong>{activity[row.tool] || 'Checking Twiggy'}</strong>
      <span className={`tool-status ${row.status ?? ''}`}>{row.status === 'ok' ? 'Completed' : row.status === 'error' ? 'Failed' : 'Running'}</span></div>
      <p>{summary(row)}</p></li>)}</ul>
  </details>;
}

function dishIllustration(dish: Dish) {
  const name = dish.name.toLowerCase();
  if (name.includes('biryani') && name.includes('chicken')) return 'chicken-biryani';
  if (name.includes('biryani') && dish.veg_type === 'veg') return 'veg-biryani';
  if (/\bdosa\b/.test(name)) return 'dosa';
  if (/\bidli\b/.test(name)) return 'idli';
  if (/\b(?:noodles|fried rice)\b/.test(name)) return 'noodles-rice';
  if (/\b(?:gulab jamun|rasmalai)\b/.test(name)) return 'dessert';
  if (/\b(?:thali|meals?)\b/.test(name)) return 'thali';
  if (/\b(?:chaat|papdi)\b/.test(name)) return 'chaat';
  return null;
}

function CatalogPhoto({ image, label }: { image: string | null; label: string }) {
  const [failed, setFailed] = useState(false);
  if (!image || failed) return <span className="letter-icon peach" aria-label="No illustration available"><Utensils size={18} /></span>;
  return <span className={`catalog-photo photo-${image}`}>
    <img src="/catalog-illustrations.jpg" alt={label} loading="lazy" decoding="async" onError={() => setFailed(true)} />
    <small aria-hidden="true">Illustration</small>
  </span>;
}

function InlineOrderTracking({ id, api }: { id: string; api: ReturnType<typeof makeApi> }) {
  const [order, setOrder] = useState<Order | null>(null);
  const [retrying, setRetrying] = useState(false);
  const [notification, setNotification] = useState('');
  const previous = useRef<Order | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    let terminal = false;
    async function subscribe() {
      while (!signal.aborted && !terminal) {
        try {
          const response = await api(`/api/agent/orders/${encodeURIComponent(id)}/events`, { signal });
          await readEvents(response, event => {
            if (signal.aborted || event.event !== 'order') return;
            const snapshot = event.data as Order;
            const prior = previous.current;
            if (prior?.order_id === snapshot.order_id) {
              if (prior.status !== snapshot.status) setNotification(journeyLabel(snapshot.status));
              else if (prior.estimated_arrival_at !== snapshot.estimated_arrival_at &&
                snapshot.estimated_arrival_at && Date.parse(snapshot.estimated_arrival_at) > Date.now()) {
                setNotification(`Updated estimated arrival: ${dateTime(snapshot.estimated_arrival_at)}`);
              }
            }
            previous.current = snapshot;
            setOrder(snapshot);
            setRetrying(false);
            terminal = terminalStatuses.has(snapshot.status);
          });
          if (!signal.aborted && !terminal) await new Promise(resolve => setTimeout(resolve, 500));
        } catch {
          if (signal.aborted) return;
          setRetrying(true);
          await new Promise(resolve => setTimeout(resolve, 3000));
        }
      }
    }
    void subscribe();
    return () => controller.abort();
  }, [id, api]);
  const stages = orderTimeline(order);
  const active = order && !terminalStatuses.has(order.status);
  const future = (value?: string | null) => value && Date.parse(value) > Date.now() ? value : null;
  const arrival = active && future(order.estimated_arrival_at);
  const packing = active && future(order.estimated_packing_at);
  const pickup = stages.find(stage => stage.key === 'picked_up')?.at;
  const time = (value: string) => <time dateTime={value}>{dateTime(value)}</time>;
  return <section className="chat-summary journey-card" aria-label="Live order status">
    <header className="journey-header">
      {order?.restaurant && <CatalogPhoto image="restaurant" label="Illustrative restaurant interior" />}
      <div><h3>{order?.restaurant?.name ?? 'Order tracking'}</h3><small>Order {id}</small></div>
      {order && <strong className="journey-status" data-status={order.status}>{statusLabel(order.status)}</strong>}
    </header>
    {order && <div className="journey-details">
      <ul className="checkout-lines">{order.items.map(item => <li key={item.dish_id} className="between">
        <span>{item.quantity} × {item.name}</span><strong>{money(item.item_total)}</strong>
      </li>)}</ul>
      <p className="between"><strong>Total {money(order.total_payable)}</strong><span>Payment not collected</span></p>
      <p className="journey-address"><strong>Delivery address</strong> {order.delivery_address}</p>
    </div>}
    {order && <div className="journey-estimate">
      <Clock3 size={18} aria-hidden="true" />
      <div>{order.delivered_at ? <strong>Delivered {time(order.delivered_at)}</strong>
        : arrival ? <><strong>Estimated arrival {time(arrival)}</strong>
          <small>{order.arrival_source === 'operator_update' ? 'Latest recorded estimate' : 'Checkout estimate'}</small></>
        : active ? <strong>Delivery time will be updated when available.</strong> : <strong>{journeyLabel(order.status)}</strong>}
        {active && order.estimated_preparation_minutes != null && <small>Estimated preparation: {order.estimated_preparation_minutes} min</small>}
        {packing && <small>Estimated packing completion: {time(packing)}</small>}
        {pickup && <small>Picked up {time(pickup)}</small>}
      </div>
    </div>}
    <p className="journey-notice" role="status" aria-atomic="true">{notification}</p>
    <ol className="journey-list" aria-label="Order journey">
      {stages.map(({ key, label, at, state }) => <li key={key} data-state={state} aria-current={state === 'active' ? 'step' : undefined}>
        <span className="journey-marker" aria-hidden="true">{state === 'complete' ? <Check size={13} />
          : state === 'exception' ? <CircleAlert size={15} /> : state === 'active' ? '•' : '–'}</span>
        <div><strong>{label}</strong><small>{state === 'active' ? 'Current stage' : state === 'complete' ? 'Completed'
          : state === 'skipped' ? 'Not recorded' : state === 'exception' ? 'Order ended'
          : order && !active ? 'Not reached' : 'Upcoming'}{at && <> · {time(at)}</>}</small></div>
      </li>)}
    </ol>
    {order?.last_updated_at && <small>Last updated {time(order.last_updated_at)}</small>}
    {retrying ? <p role="status">Reconnecting to order updates…</p> : !order && <p role="status">Loading order status…</p>}
  </section>;
}

export function CatalogCards({ restaurants = [], dishes = [], onMenu, onAdd, busy, quantities = false }: {
  restaurants?: Restaurant[]; dishes?: Dish[]; onMenu: (restaurant: Restaurant) => void;
  onAdd: (dish: Dish, quantity: number) => void; busy: boolean; quantities?: boolean;
}) {
  return <div className="catalog-grid">
    {restaurants.map(row => <article className="catalog-card" key={row.id}>
      <CatalogPhoto image="restaurant" label="Illustrative restaurant interior" /><div><h3>{row.name}</h3><p>{row.cuisine} · {row.city}</p>
        {(row.rating != null || row.price_band != null) && <p>{row.rating != null && `${row.rating}/5 rating`}{row.rating != null && row.price_band != null && ' · '}{row.price_band != null && `Price band ${row.price_band}/4`}</p>}
        <small>{row.is_open ? (row.delivery_eta_minutes ? `From ${row.delivery_eta_minutes} min` : 'Open') : 'Closed'} · {row.open_hours}</small></div>
      <button type="button" className="secondary compact" onClick={() => onMenu(row)}>Menu <ArrowRight size={14} /></button>
    </article>)}
    {dishes.map(row => <article className="catalog-card" key={row.id}>
      <CatalogPhoto image={dishIllustration(row)} label={`Illustrative photo for ${row.name}`} /><div><h3>{row.name}</h3><p>{money(row.price)} · {statusLabel(row.veg_type)}</p>
      {row.restaurant_name && <p>{row.restaurant_name}{row.restaurant_city && ` · ${row.restaurant_city}`}</p>}
      {row.recommendation_reason && <small>{row.recommendation_reason}</small>}
      <small>{row.is_orderable ? 'Available to order' : 'Currently unavailable'}</small>
      <small>{row.delivery_eta_minutes ? `${row.delivery_eta_minutes} min delivery estimate` : `${row.prep_minutes} min prep`}</small>
      {!row.allergens?.length && <small>Allergen information unavailable</small>}
      <details className="dish-details"><summary>Dish details</summary><small>Spice level {row.spice_level || 'unknown'}.</small>
        <small>{row.allergens?.length ? `Catalog allergens: ${row.allergens.map(statusLabel).join(', ')}` : 'No allergen details provided by the catalog.'}</small></details></div>
      {quantities ? <form className="dish-actions" onSubmit={event => {
        event.preventDefault();
        const quantity = Number(new FormData(event.currentTarget).get('quantity'));
        if (Number.isSafeInteger(quantity) && quantity > 0 && quantity <= 2147483647) onAdd(row, quantity);
      }}>
        <label>Qty <input name="quantity" aria-label={`Quantity for ${row.name}`} type="number" min="1" max="2147483647" step="1" defaultValue="1" required disabled={busy || !row.is_orderable} /></label>
        <button type="submit" className="secondary compact" disabled={busy || !row.is_orderable}>Add to cart <Plus size={14} /></button>
      </form> : <button type="button" className="secondary compact" disabled={busy || !row.is_orderable} onClick={() => onAdd(row, 1)}>Add <Plus size={14} /></button>}
    </article>)}
  </div>;
}

export function ChatMessages({ messages, busy, onMenu, onAdd, onMore, onTrack, pending, budget, onDecision, onDelivery, api }: {
  messages: Message[]; busy: boolean; onMenu: (restaurant: Restaurant) => void; onAdd: (dish: Dish, quantity: number) => void;
  onMore: () => void;
  api: ReturnType<typeof makeApi>;
  onTrack: (id: string) => void; pending: Pending | null; budget: string | null;
  onDecision: (value: 'approve' | 'decline') => void; onDelivery: (values: Record<string, string | null>) => void;
}) {
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => { end.current?.scrollIntoView({ block: 'nearest' }); }, [messages, busy]);
  const latestCards = messages.findLastIndex(message => message.dishes?.length || message.trace?.some(row =>
    ['get_menu', 'search_dishes', 'recommend_dishes', 'search_restaurants'].includes(row.tool)));
  return <section aria-label="Conversation" className="messages" aria-live="polite">
    {messages.map((message, index) => {
      const restaurantRows = message.trace?.findLast(row => row.tool === 'search_restaurants')?.result?.restaurants as Restaurant[] | undefined;
      const dishRows = message.dishes ?? message.trace?.flatMap(row => Array.isArray(row.result?.dishes) ? row.result.dishes as Dish[] : []) ?? [];
      const dishes = [...new Map(dishRows.map(row => [row.id, row])).values()];
      const latest = index === messages.length - 1;
      const active = latest && pending && message.preview?.confirmation_id === pending.confirmation_id ? pending : null;
      return <article key={index} className={`chat-row ${message.role}`}>
        {message.role === 'assistant' && <span className="letter-icon peach"><Sparkles size={18} /></span>}
        <div className="message-body"><strong>{message.role === 'user' ? 'You' : 'Genie'}</strong>
          {message.text ? <p className={`message-text${message.code?.startsWith('provider_') ? ' error-text' : ''}`}
            role={message.code?.startsWith('provider_') ? 'alert' : undefined}>{message.text}</p> : busy && <p className="thinking" role="status">Working on your request…</p>}
          {!!message.trace?.length && <ToolTrace traces={message.trace} />}
          {message.cart && <div className="chat-summary" aria-label="Cart summary"><h3>Your cart</h3>
            {message.cart.restaurants.map(restaurant => <p className="muted" key={restaurant.id}>{restaurant.name} · {restaurant.city}</p>)}
            {message.cart.items.length > 0 && <ul className="checkout-lines">{message.cart.items.map(row => <li className="between" key={row.item_id}><span>{row.name} × {row.quantity}</span><strong>{money(row.item_total)}</strong></li>)}</ul>}
            <div className="between"><span>Subtotal</span><strong>{money(message.cart.subtotal)}</strong></div>
            <div className="between"><span>Estimated total</span><strong>{money(message.cart.estimated_total)}</strong></div></div>}
          {message.preview && <div className="chat-summary" aria-label="Order summary"><h3>Your order summary</h3>
            <Checkout quote={message.preview} pending={active} budget={budget} busy={busy} onDecision={onDecision} inline /></div>}
          {latest && message.cart && ['delivery_address_required', 'delivery_city_mismatch'].includes(message.code ?? '') &&
            <DeliveryForm busy={busy} city={message.cart.restaurants[0]?.city} onSave={onDelivery} />}
          {message.order && messages.findLastIndex(row => row.order?.order_id === message.order?.order_id) === index && <>
            <InlineOrderTracking key={message.order.order_id} id={message.order.order_id} api={api} />
            <button type="button" className="secondary" onClick={() => onTrack(message.order!.order_id)}>Track order <ArrowRight size={15} /></button></>}
          {index === latestCards && !!dishes.length &&
            <><CatalogCards dishes={dishes} onMenu={onMenu} onAdd={onAdd} busy={busy} quantities />
              {message.has_more_dishes && <button className="secondary" type="button" disabled={busy} onClick={onMore}>Show more food options</button>}</>}
          {latest && !dishes.length && !!restaurantRows?.length &&
            <CatalogCards restaurants={restaurantRows.slice(0, 6)} onMenu={onMenu} onAdd={onAdd} busy={busy} />}
        </div>
      </article>;
    })}<div ref={end} />
  </section>;
}

function DeliveryForm({ city, busy, onSave }: { city?: string; busy: boolean; onSave: (values: Record<string, string | null>) => void }) {
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const value = (key: string) => String(data.get(key) ?? '').trim() || null;
    onSave({ delivery_address: value('address'), city: value('city'), latitude: value('latitude'), longitude: value('longitude') });
  }
  return <form className="chat-summary delivery-form" onSubmit={submit} aria-label="Delivery details">
    <label>Delivery address<textarea name="address" autoComplete="street-address" required maxLength={500} /></label>
    <label>Delivery city<input name="city" autoComplete="address-level2" placeholder={city} required maxLength={80} /></label>
    <div className="form-grid"><label>Latitude<input name="latitude" type="number" step="0.00000001" min="-90" max="90" /></label>
      <label>Longitude<input name="longitude" type="number" step="0.00000001" min="-180" max="180" /></label></div>
    <p className="muted">Add both coordinates if you want an estimated delivery time.</p>
    <button className="primary" disabled={busy} type="submit">Save and review order</button>
  </form>;
}

export function CartPanel({ cart, budget, busy, onQuantity, onRemove, onClear, onCheckout, onBrowse }: {
  cart: Cart | null; budget: string | null; busy: boolean; onQuantity: (id: string, quantity: number) => void;
  onRemove: (id: string) => void; onClear: () => void; onCheckout: () => void; onBrowse: () => void;
}) {
  return <aside className="cart-panel" aria-label="Shopping cart" id="cart-panel" tabIndex={-1}>
    <div className="cart-heading"><span className="letter-icon peach"><ShoppingBag size={20} /></span><div><h2>Your cart</h2><p>{cart?.item_count || 0} {cart?.item_count === 1 ? 'item' : 'items'}</p></div></div>
    {cart?.items.length ? <div className="cart-content">
      <p className="cart-restaurant"><Utensils size={16} /> {cart.restaurants.map(row => `${row.name} · ${row.city}`).join(', ')}</p>
      <ul className="cart-lines">{cart.items.map(line => <li key={line.item_id}>
        <div className="between"><strong>{line.name}</strong><span>{money(line.item_total)}</span></div>
        <div className="between"><div className="quantity"><button aria-label={`Decrease ${line.name} quantity`} disabled={busy || line.quantity < 2} onClick={() => onQuantity(line.item_id, line.quantity - 1)}><Minus size={14} /></button>
          <span>{line.quantity}</span><button aria-label={`Increase ${line.name} quantity`} disabled={busy || !line.is_available || !line.matches_profile} onClick={() => onQuantity(line.item_id, line.quantity + 1)}><Plus size={14} /></button></div>
          <button className="icon-button" aria-label={`Remove ${line.name}`} disabled={busy} onClick={() => onRemove(line.item_id)}><Trash2 size={16} /></button></div>
        {(!line.is_available || !line.matches_profile) && <small className="error-text">{!line.is_available ? 'Currently unavailable' : 'Conflicts with your profile'}</small>}
        {line.allergen_data_available === false && <small>Allergen information unavailable</small>}
      </li>)}</ul><button className="text-button" disabled={busy} onClick={onClear}>Clear cart</button>
    </div> : <div className="cart-empty"><span className="bag-illustration"><ShoppingBag size={45} strokeWidth={1.35} /><Sparkles size={17} /></span>
      <h3>Nothing in your cart yet</h3><p>Ask Genie to find a dish or browse the menu to get started.</p><button className="text-button" onClick={onBrowse}>Explore food <ArrowRight size={15} /></button></div>}
    <div className="cart-footer"><div className="between"><span>Profile budget</span><span>{budget ? money(budget) : 'Not set'}</span></div>
      <div className="between subtotal"><strong>Subtotal</strong><strong>{money(cart?.subtotal ?? 0)}</strong></div>
      <button className="primary full" disabled={busy || !cart?.items.length} onClick={onCheckout}>Review checkout <ArrowRight size={17} /></button>
      <p><CircleHelp size={14} /> You’ll review and approve before ordering.</p>
    </div>
  </aside>;
}

export function Dialog({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => { const dialog = ref.current; dialog?.showModal(); return () => dialog?.close(); }, []);
  return <dialog ref={ref} onCancel={event => { event.preventDefault(); onClose(); }} aria-label={title} className="dialog">
    <div className="between dialog-heading"><h2>{title}</h2><button type="button" className="icon-button" aria-label="Close dialog" onClick={onClose}><X size={20} /></button></div>
    {children}
  </dialog>;
}

export function Checkout({ quote, pending, budget, busy, onDecision, inline = false }: { quote: Quote; pending: Pending | null; budget: string | null;
  busy: boolean; onDecision: (value: 'approve' | 'decline') => void; inline?: boolean }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => { if (!pending) return; const timer = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(timer); }, [pending]);
  const expired = pending !== null && now >= Date.parse(pending.expires_at);
  return <><p className="checkout-restaurant"><Utensils size={18} /> <strong>{quote.restaurant.name}</strong> · {quote.restaurant.city}</p>
    <ul className="checkout-lines">{quote.items.map(row => <li className="between" key={row.dish_id}><span>{row.quantity} × {row.name} <small>{money(row.unit_price)} each</small></span><strong>{money(row.item_total)}</strong></li>)}</ul>
    <dl className="checkout-meta"><dt>Deliver to</dt><dd>{quote.delivery_address}</dd><dt>Estimated delivery</dt><dd>{quote.delivery_eta_minutes == null ? 'Unavailable' : `${quote.delivery_eta_minutes} minutes`}</dd>
      <dt>Profile budget</dt><dd>{budget ? money(budget) : 'Not set'}</dd><dt>Subtotal</dt><dd>{money(quote.subtotal)}</dd><dt>Total payable</dt><dd><strong>{money(quote.total_payable)}</strong></dd></dl>
    {pending && <p className="muted">Delivery is checked by city when supplied. Pincode coverage and live courier availability are unavailable.</p>}
    <p className="muted">This checkout does not collect payment.</p>
    {pending?.requires_second && <p className="notice">{pending.stage === 1 ? 'This order exceeds ₹2,000. You’ll confirm the total twice.' : 'Confirm the total once more to place this order.'}</p>}
    {expired && <p role="alert" className="error-text">This quote expired. Request a fresh checkout preview.</p>}
    {pending && <div className="actions"><button className="secondary" disabled={busy || expired} onClick={() => onDecision('decline')}>{inline ? 'No' : 'Decline quote'}</button>
      <button className="primary" disabled={busy || expired} onClick={() => onDecision('approve')}>{inline ? (pending.stage === 2 ? 'Yes, confirm again' : 'Yes') : pending.stage === 2 ? 'Confirm again and place order' : pending.requires_second ? 'Approve quote' : 'Approve and place order'}</button></div>}
  </>;
}

const foodAllergens = [
  ['peanut', 'Peanuts'], ['tree_nut', 'Tree nuts'], ['dairy', 'Milk / Dairy'], ['egg', 'Eggs'], ['soy', 'Soy'],
  ['gluten', 'Wheat / Gluten'], ['shellfish', 'Shellfish'], ['fish', 'Fish'], ['sesame', 'Sesame'],
];
const emptyAllergens = new Set(['none', 'null', 'not_provided', 'no_allergies', 'no_known_allergies']);

export function readFoodPreferences(data: FormData) {
  const value = (key: string) => String(data.get(key) ?? '').trim() || null;
  const list = (key: string) => [...new Map((value(key) ?? '').split(',').map(item => item.trim())
    .filter(Boolean).map(item => [item.toLowerCase(), item])).values()];
  const status = value('allergy_information_status') ?? 'not_provided';
  return { gender: value('gender'), diet: value('diet'), allergy_information_status: status,
    allergens: status === 'reported' ? data.getAll('allergens').map(String) : [],
    other_allergies: status === 'reported' ? [...new Set(list('other_allergies').map(item => item.toLowerCase().replace(/[\s-]+/g, '_')))]
      .filter(item => !emptyAllergens.has(item)) : [],
    preferred_cuisines: list('preferred_cuisines'), preferred_food_categories: list('preferred_food_categories'),
    spice_preference: value('spice_preference') };
}

export function FoodPreferencesFields({ profile }: { profile?: FoodProfile }) {
  const [status, setStatus] = useState(profile?.allergy_information_status ?? 'not_provided');
  const [selected, setSelected] = useState(profile?.allergens ?? []);
  const custom = [...new Set([...(profile?.other_allergies ?? []), ...(profile?.allergens ?? []).filter(value => !foodAllergens.some(([key]) => key === value))])];
  const [other, setOther] = useState(custom.length > 0);
  const [otherText, setOtherText] = useState(custom.map(value => value.replaceAll('_', ' ')).join(', '));
  return <>
    <div className="form-grid">
      <label>Gender<select name="gender" defaultValue={profile?.gender ?? ''}><option value="">Skip</option><option value="male">Male</option>
        <option value="female">Female</option><option value="non_binary">Non-binary</option><option value="prefer_not_to_say">Prefer not to say</option><option value="other">Other</option></select></label>
      <label>Dietary preference<select name="diet" defaultValue={profile?.diet ?? ''}><option value="">No specific preference</option>
        <option value="veg">Vegetarian</option><option value="vegan">Vegan</option><option value="egg">Eggetarian</option><option value="nonveg">Non-vegetarian</option><option value="jain">Jain</option></select></label>
    </div>
    <fieldset className="food-allergies"><legend>Do you have any food allergies or ingredients you need to avoid?</legend>
      <label>Allergy information<select name="allergy_information_status" value={status} onChange={event => setStatus(event.target.value as FoodProfile['allergy_information_status'])}>
        <option value="not_provided">Not provided / unsure</option><option value="no_known">No known food allergies</option><option value="reported">I have allergies or ingredients to avoid</option>
      </select></label>
      {status === 'reported' && <><div className="allergy-options">
        {foodAllergens.map(([value, label]) => <label key={value}><input type="checkbox" name="allergens" value={value} checked={selected.includes(value)}
          onChange={event => setSelected(previous => event.target.checked ? [...previous, value] : previous.filter(item => item !== value))} />{label}</label>)}
        <label><input type="checkbox" checked={other} onChange={event => setOther(event.target.checked)} />Other</label>
      </div>{other && <label>Other allergies<input name="other_allergies" value={otherText} onChange={event => setOtherText(event.target.value)} required placeholder="Separate ingredients with commas" /></label>}</>}
      <small>Catalog labels may be incomplete. They cannot verify cross-contact.</small>
    </fieldset>
    <div className="form-grid">
      <label>Preferred cuisines<input name="preferred_cuisines" defaultValue={profile?.preferred_cuisines.join(', ')} placeholder="South Indian, Chinese" /><small>Separate with commas.</small></label>
      <label>Favourite food categories<input name="preferred_food_categories" defaultValue={profile?.preferred_food_categories.join(', ')} placeholder="Dosa, biryani" /><small>Separate with commas.</small></label>
    </div>
    <label>Spice preference<select name="spice_preference" defaultValue={profile?.spice_preference ?? ''}><option value="">No preference</option>
      <option value="mild">Mild</option><option value="spicy">Spicy</option></select></label>
  </>;
}

export function ProfileForm({ profile, busy, onSave }: { profile: Profile; busy: boolean; onSave: (values: Record<string, unknown>) => void }) {
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const value = (name: string) => String(data.get(name) ?? '').trim() || null;
    const { allergy_information_status, allergens, other_allergies, ...preferences } = readFoodPreferences(data);
    const sameLabels = (first: string[], second: string[]) => first.length === second.length && first.every(label => second.includes(label));
    const allergyChanged = allergy_information_status !== profile.allergy_information_status ||
      !sameLabels(allergens, profile.allergens) || !sameLabels(other_allergies, profile.other_allergies);
    onSave({ ...preferences, ...(allergyChanged ? { allergy_information_status, allergens, other_allergies } : {}),
      first_name: value('first_name'), last_name: value('last_name'),
      display_name: value('display_name'), city: value('city'), default_budget: value('default_budget'),
      delivery_address: value('delivery_address'), latitude: value('latitude'), longitude: value('longitude'),
      use_order_history: data.has('use_order_history'), reset_order_memory: data.has('reset_order_memory') });
    const reset = event.currentTarget.elements.namedItem('reset_order_memory');
    if (reset instanceof HTMLInputElement) reset.checked = false;
  }
  return <form className="profile-form" onSubmit={submit}>
    <div className="form-grid"><label>First name<input name="first_name" autoComplete="given-name" defaultValue={profile.first_name ?? ''} maxLength={49} /></label>
      <label>Last name<input name="last_name" autoComplete="family-name" defaultValue={profile.last_name ?? ''} maxLength={49} /></label></div>
    <div className="form-grid"><label>Name<input name="display_name" defaultValue={profile.display_name ?? ''} maxLength={100} /></label>
    <label>City<input name="city" defaultValue={profile.city ?? ''} maxLength={100} /></label>
    <label>Budget (₹)<input name="default_budget" type="number" min="0.01" step="0.01" defaultValue={profile.default_budget ?? ''} /></label></div>
    <FoodPreferencesFields key={JSON.stringify([profile.allergy_information_status, profile.allergens, profile.other_allergies])} profile={profile} />
    <fieldset className="food-allergies"><legend>Past orders</legend><div className="allergy-options">
      <label><input type="checkbox" name="use_order_history" defaultChecked={profile.use_order_history} />Use delivered orders for suggestions</label>
      <label><input type="checkbox" name="reset_order_memory" />Forget earlier order suggestions</label>
    </div><small>Your order history stays available in Orders.</small></fieldset>
    <label>Delivery address<textarea name="delivery_address" rows={2} maxLength={500} defaultValue={profile.delivery_address ?? ''} /></label>
    <div className="form-grid"><label>Latitude<input name="latitude" type="number" step="0.00000001" min="-90" max="90" defaultValue={profile.latitude ?? ''} /></label>
    <label>Longitude<input name="longitude" type="number" step="0.00000001" min="-180" max="180" defaultValue={profile.longitude ?? ''} /></label></div>
    <p className="muted">Enter both coordinates to see estimated delivery times.</p><button disabled={busy} className="primary" type="submit">Save profile</button>
  </form>;
}

export function SearchForm({ onSearch, busy, budget }: { onSearch: (filters: URLSearchParams, dish: boolean) => void;
  busy: boolean; budget?: string | null }) {
  const [dish, setDish] = useState(false);
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const params = new URLSearchParams({ limit: '24' });
    for (const [key, value] of new FormData(event.currentTarget)) if (String(value).trim()) params.set(key, String(value).trim());
    onSearch(params, dish);
  }
  return <form onSubmit={submit} className="search-form"><div className="form-grid"><label>Search for<select value={dish ? 'dishes' : 'restaurants'} onChange={event => setDish(event.target.value === 'dishes')}><option value="restaurants">Restaurants</option><option value="dishes">Dishes</option></select></label>
    <label>{dish ? 'Dish name' : 'Restaurant name'}<input key={dish ? 'dish' : 'restaurant'} name={dish ? 'dish_name' : 'name'} maxLength={80} placeholder={dish ? 'e.g. Paneer Biryani' : 'Exact restaurant name'} /></label>
    <label>City<input name="city" placeholder="Use profile city" maxLength={80} /></label><label>Cuisine<input name="cuisine" placeholder="Any cuisine" maxLength={80} /></label>
    {dish && <><label>Diet filter<select name="diet"><option value="">Use profile preference</option><option value="veg">Vegetarian</option><option value="nonveg">Non-vegetarian</option><option value="egg">Eggetarian</option><option value="jain">Jain</option></select></label>
      <label>Maximum price (₹)<input name="max_price" type="number" min="0" step="0.01" /></label></>}</div>
    {!dish && budget && <small>Restaurants must have an eligible dish within your {money(budget)} profile budget.</small>}
    <button type="submit" className="primary" disabled={busy}><Search size={17} /> Search catalog</button></form>;
}

export function OrderHistory({ orders, selected, onTrack, refresh, onCancel, busy }: { orders: Order[]; selected: Order | null;
  onTrack: (id: string) => void; refresh: () => void; onCancel: (order: Order, reason: string) => void; busy: boolean }) {
  return <><button type="button" className="secondary" onClick={refresh} disabled={busy}><ArrowDown size={16} /> Refresh orders</button>
    {orders.length ? <ul className="order-list">{orders.map(order => <li key={order.order_id}><button className="order-card" type="button" onClick={() => onTrack(order.order_id)}>
      <div><strong>{order.restaurant?.name ?? 'Order'}</strong><small>{dateTime(order.created_at)}</small></div><div><span className="status-tag">{statusLabel(order.status)}</span><strong>{money(order.total_payable)}</strong></div></button></li>)}</ul> : <p className="empty-inline">No orders to show.</p>}
    {selected && <section className="tracking" aria-label="Order tracking"><div className="between"><h2>Track order</h2><span className="status-tag">{statusLabel(selected.status)}</span></div>
      <small className="order-id">{selected.order_id}</small><p>{selected.delivery_address}</p>
      <ul className="checkout-lines">{selected.items.map(item => <li key={item.dish_id} className="between"><span>{item.quantity} × {item.name}</span><strong>{money(item.item_total)}</strong></li>)}</ul>
      <ol className="timeline">{selected.status_history.map((entry, index) => <li key={index}><Clock3 size={16} /><span><strong>{statusLabel(entry.new_status)}</strong><small>{dateTime(entry.changed_at)}{entry.reason ? ` · ${entry.reason}` : ''}</small></span></li>)}</ol>
      {['placed', 'pending', 'accepted'].includes(selected.status) && <form className="cancel-form" onSubmit={event => { event.preventDefault(); onCancel(selected, String(new FormData(event.currentTarget).get('reason'))); }}>
        <label>Cancellation reason<input name="reason" required maxLength={500} /></label><button className="secondary" disabled={busy} type="submit">Cancel order</button>
      </form>}
    </section>}
  </>;
}
