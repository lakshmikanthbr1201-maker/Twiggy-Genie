import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import { ArrowRight, ArrowUp, Compass, History, LogIn, LogOut, MapPin, Menu, MessageSquare,
  Plus, ShoppingBag, Sparkles, UserRound, X } from 'lucide-react';
import { createRoot } from 'react-dom/client';
import { activeQuote, ApiRequestError, conversationPath, json, makeApi, quoteReply, type Cart, type Conversation, type Detail,
  type Dish, type Message, type Order, type Pending, type Profile, type Quote, type Restaurant, type Trace, type Turn } from './api';
import { readEvents, type StreamEvent } from './protocol';
import { CartPanel, CatalogCards, ChatMessages, Checkout, Dialog, FoodPreferencesFields, OrderHistory, ProfileForm, SearchForm, ToolTrace, Welcome, dateTime, readFoodPreferences } from './views';
import './style.css';

const STORAGE = 'twiggy.genie.session';
const REGISTRATION_PASSWORD_MINIMUM = 8;
const PASSWORD_MAXIMUM = 128;
type AuthMode = 'login' | 'register';
type AccountDraft = { first_name: string; last_name: string; email: string; password: string; confirm_password: string };
type Page = 'chat' | 'catalog' | 'orders' | 'profile';
const tabs = [
  { id: 'chat', label: 'Genie chat', icon: MessageSquare },
  { id: 'catalog', label: 'Explore', icon: Compass },
  { id: 'orders', label: 'Orders', icon: History },
] as const;
const messageOf = (error: unknown) => error instanceof Error && error.name === 'TimeoutError'
  ? 'The connection took too long. Try again shortly.'
  : error instanceof Error ? error.message : 'Something went wrong.';

function updateActivity(assistant: Message, { event, data }: StreamEvent) {
  if (event === 'delta') assistant.text += (data as { text: string }).text;
  if (event === 'tool_call') assistant.trace = [...(assistant.trace || []), data as Trace];
  if (event === 'tool_result') {
    const rows = [...(assistant.trace || [])];
    const result = data as Trace;
    const index = rows.findLastIndex(row => row.tool === result.tool && !row.status);
    if (index < 0) rows.push(result); else rows[index] = result;
    assistant.trace = rows;
  }
  if (event === 'error') throw new Error((data as { message: string }).message);
}

function AuthDialog({ mode, setMode, onClose, onLogin }: { mode: AuthMode; setMode: (mode: AuthMode) => void;
  onClose: () => void; onLogin: (token: string) => void }) {
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [accountDraft, setAccountDraft] = useState<AccountDraft | null>(null);
  const [step, setStep] = useState<1 | 2>(1);
  const register = mode === 'register';
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    const password = String(step === 2 && register ? accountDraft?.password ?? '' : values.get('password') ?? '');
    const passwordLength = Array.from(password).length;
    if (register && passwordLength < REGISTRATION_PASSWORD_MINIMUM) {
      setError(`Use at least ${REGISTRATION_PASSWORD_MINIMUM} characters for your password.`);
      return;
    }
    if (passwordLength > PASSWORD_MAXIMUM) {
      setError(`Use no more than ${PASSWORD_MAXIMUM} characters for your password.`);
      return;
    }
    if (register && step === 1) {
      const confirm_password = String(values.get('confirm_password') ?? '');
      if (password !== confirm_password) { setError('Passwords do not match.'); return; }
      const first_name = String(values.get('first_name') ?? '').trim();
      const last_name = String(values.get('last_name') ?? '').trim();
      if (!first_name || !last_name) { setError('Enter your first and last name.'); return; }
      setAccountDraft({ first_name, last_name, email: String(values.get('email') ?? ''), password, confirm_password });
      setError(''); setStep(2);
      return;
    }
    const credentials = { email: register ? accountDraft?.email : values.get('email'), password };
    const api = makeApi(null, () => undefined);
    setBusy(true);
    setError('');
    let created = false;
    try {
      if (register) {
        const skip = (event.nativeEvent as SubmitEvent).submitter?.getAttribute('name') === 'skip_preferences';
        const profile = skip ? undefined : readFoodPreferences(values);
        if (profile?.allergy_information_status === 'reported' && !profile.allergens.length && !profile.other_allergies.length) {
          setError('Select or enter at least one ingredient to avoid.');
          return;
        }
        await json(api, '/api/auth/register', 'POST', { ...accountDraft, profile });
        created = true;
      }
      const session = await json<{ access_token: string }>(api, '/api/auth/login', 'POST', credentials);
      onLogin(session.access_token);
    } catch (issue) {
      if (created) {
        setAccountDraft(null); setStep(1);
        setMode('login');
        setError(`Account created. Sign in to continue. ${messageOf(issue)}`);
      } else if (register && issue instanceof ApiRequestError && issue.fields.includes('body.password')) {
        setError(`Choose a less predictable password of ${REGISTRATION_PASSWORD_MINIMUM}–${PASSWORD_MAXIMUM} characters.`);
      } else {
        setError(messageOf(issue));
      }
    } finally { setBusy(false); }
  }
  const preferences = register && step === 2;
  return <Dialog title={preferences ? 'Set your food preferences' : register ? 'Create your account' : 'Welcome back'} onClose={() => { if (!busy) onClose(); }}>
    {register && <p className="muted" role="status">Step {step} of 2 · {preferences ? 'Optional profile details' : 'Account details'}</p>}
    {!register && <p className="muted">Sign in to your conversations, cart, and orders.</p>}
    <form key={`${mode}-${step}`} onSubmit={submit} className="auth-form">
      {preferences ? <FoodPreferencesFields /> : <>
        {register && <div className="form-grid"><label>First name<input required name="first_name" autoComplete="given-name" maxLength={49} defaultValue={accountDraft?.first_name} /></label>
          <label>Last name<input required name="last_name" autoComplete="family-name" maxLength={49} defaultValue={accountDraft?.last_name} /></label></div>}
        <label>Email<input required type="email" name="email" autoComplete="email" defaultValue={register ? accountDraft?.email : undefined} /></label>
        <label>Password<input required type="password" name="password" defaultValue={register ? accountDraft?.password : undefined}
          autoComplete={register ? 'new-password' : 'current-password'} minLength={register ? REGISTRATION_PASSWORD_MINIMUM : 1}
          aria-describedby={register ? 'registration-password-help' : undefined} /></label>
        {register && <small id="registration-password-help">Use a strong password of at least {REGISTRATION_PASSWORD_MINIMUM} characters.</small>}
        {register && <label>Confirm password<input required type="password" name="confirm_password" autoComplete="new-password" defaultValue={accountDraft?.confirm_password} /></label>}
      </>}
      {error && <p className="error-text" role="alert">{error}</p>}
      <button type="submit" className="primary full" disabled={busy}>{busy ? 'Please wait…' : preferences ? 'Create account' : register ? 'Continue' : 'Sign in'} <ArrowRight size={17} /></button>
      {preferences && <div className="actions"><button type="button" className="secondary" disabled={busy} onClick={() => { setStep(1); setError(''); }}>Back</button>
        <button type="submit" name="skip_preferences" className="text-button" disabled={busy} formNoValidate>Skip preferences</button></div>}
    </form>
    <button type="button" className="text-button" disabled={busy} onClick={() => { setError(''); setAccountDraft(null); setStep(1); setMode(register ? 'login' : 'register'); }}>
      {register ? 'Already registered? Sign in' : 'New to Twiggy? Create an account'}
    </button>
  </Dialog>;
}

function Workspace({ token, expired, onLogout, onAuth, initialDraft }: { token: string | null; expired: boolean;
  onLogout: () => void; onAuth: (draft?: string) => void; initialDraft: string }) {
  const mounted = useRef(true);
  const api = useMemo(() => makeApi(token, () => { if (mounted.current) onLogout(); }), [token, onLogout]);
  const [page, setPage] = useState<Page>('chat');
  const [draft, setDraft] = useState(initialDraft);
  const [busy, setBusy] = useState(false);
  const lock = useRef(false);
  const stream = useRef<AbortController | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState(expired ? 'You are signed out. Sign in to continue.' : '');
  const [sidebar, setSidebar] = useState(false);
  const [profile, setProfile] = useState<Profile | null>(null);
  const [cart, setCart] = useState<Cart | null>(null);
  const [history, setHistory] = useState<Conversation[]>([]);
  const [historyMore, setHistoryMore] = useState(false);
  const [clearHistory, setClearHistory] = useState(false);
  const [conversation, setConversation] = useState<string | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [pending, setPending] = useState<Pending | null>(null);
  const [checkout, setCheckout] = useState(false);
  const [catalog, setCatalog] = useState<{ restaurants?: Restaurant[]; dishes?: Dish[] } | null>(null);
  const [menu, setMenu] = useState<Restaurant | null>(null);
  const [catalogLoading, setCatalogLoading] = useState(false);
  const [orders, setOrders] = useState<Order[]>([]);
  const [orderMore, setOrderMore] = useState(false);
  const [order, setOrder] = useState<Order | null>(null);
  const entry = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; stream.current?.abort(); };
  }, []);

  async function refreshCart(signal?: AbortSignal) {
    if (token) setCart(await json<Cart>(api, '/api/cart', 'GET', undefined, signal));
  }
  async function loadHistory(offset = 0, signal?: AbortSignal) {
    const rows = await json<Conversation[]>(api, `/api/agent/conversations?limit=20&offset=${offset}`, 'GET', undefined, signal);
    setHistory(previous => [...new Map([...(offset ? previous : []), ...rows].map(row => [row.conversation_id, row])).values()]);
    setHistoryMore(rows.length === 20);
  }
  useEffect(() => {
    if (!token) return;
    void Promise.all([json<Profile>(api, '/api/profile').then(setProfile), refreshCart(), loadHistory()]).catch(issue => {
      if (mounted.current) setError(messageOf(issue));
    });
  }, [api, token]);

  async function run(action: () => Promise<void>) {
    if (lock.current) return;
    setBusy(true); lock.current = true; setError(''); setNotice('');
    try { await action(); }
    catch (issue) { if (mounted.current) setError(messageOf(issue)); }
    finally { lock.current = false; if (mounted.current) setBusy(false); }
  }

  async function recoverSavedTurn(id: string | null, previousCount: number) {
    if (!id) return false;
    const recoveryDeadline = AbortSignal.timeout(8_000);
    for (const delay of [250, 500, 1000, 2000, 3000]) {
      await new Promise(resolve => setTimeout(resolve, delay));
      if (!mounted.current || recoveryDeadline.aborted) return false;
      const saved = await json<Detail>(api, conversationPath(id), 'GET', undefined, recoveryDeadline).catch(() => null);
      if (saved && saved.messages.length > previousCount) {
        setMessages(saved.messages); setPending(saved.pending_approval); setCheckout(false);
        if (saved.messages.slice(previousCount).some(row => row.profile_updated)) {
          const updated = await json<Profile>(api, '/api/profile', 'GET', undefined, recoveryDeadline).catch(() => null);
          if (updated && mounted.current) setProfile(updated);
        }
        setNotice('Recovered the saved response.');
        return true;
      }
    }
    return false;
  }

  async function refreshAfterTurn(profileUpdated = false) {
    if (!mounted.current) return;
    const deadline = AbortSignal.timeout(4_000);
    const refreshes = [refreshCart(deadline), loadHistory(0, deadline)];
    if (profileUpdated) refreshes.push(json<Profile>(api, '/api/profile', 'GET', undefined, deadline).then(setProfile));
    await Promise.allSettled(refreshes);
  }

  function send(text: string, openPreview = false, delivery?: Record<string, string | null>) {
    const content = text.trim();
    if (!content || lock.current) return;
    if (!token) { onAuth(content); return; }
    const decision = quoteReply(content, messages, pending);
    if (decision) { decide(decision, content); return; }
    void run(async () => {
      if (delivery) setProfile(await json<Profile>(api, '/api/profile', 'PUT', delivery));
      setPage('chat'); setDraft(''); setPending(null);
      const controller = new AbortController(); stream.current = controller;
      const previous = [...messages, { role: 'user' as const, text: content }];
      const assistant: Message = { role: 'assistant', text: '', trace: [] };
      setMessages([...previous, { ...assistant }]);
      let finished = false;
      let savedId = conversation;
      try {
        const response = await api(conversation ? `${conversationPath(conversation)}/messages` : '/api/agent/chat', {
          method: 'POST', body: JSON.stringify({ message: content, stream: true }),
          signal: AbortSignal.any([controller.signal, AbortSignal.timeout(95_000)]),
        });
        await readEvents(response, ({ event, data }) => {
          if (!mounted.current) return;
          updateActivity(assistant, { event, data });
          switch (event) {
            case 'conversation': savedId = (data as Conversation).conversation_id; setConversation(savedId); break;
            case 'message': {
              const turn = data as Turn;
              Object.assign(assistant, turn); finished = true;
              if (turn.cart) setCart(turn.cart);
              if (turn.code && ['provider_timeout', 'provider_rate_limited', 'provider_unavailable'].includes(turn.code)) {
                setDraft(content);
              }
              setPending(turn.pending_approval);
              if (!turn.pending_approval) setCheckout(false);
              if (openPreview && turn.preview && turn.pending_approval) setCheckout(true);
              break;
            }
          }
          setMessages([...previous, { ...assistant }]);
        });
        if (!finished) throw new Error('The chat stream was interrupted. Reopen the conversation to recover the saved response.');
      } catch (issue) {
        if (issue instanceof ApiRequestError) {
          if (mounted.current) { setMessages(messages); setPending(pending); setDraft(content); }
          if (issue.code === 'conversation_busy') {
            throw new Error('This chat is still finishing its previous turn. Wait briefly or open a new chat.');
          }
          throw issue;
        }
        if (await recoverSavedTurn(savedId, messages.length)) return;
        if (mounted.current && !assistant.text) setMessages([...previous, { ...assistant, text: 'Genie could not finish this response.' }]);
        throw issue;
      } finally {
        await refreshAfterTurn(assistant.profile_updated);
        stream.current = null;
      }
    });
  }

  function newChat() {
    if (busy) return;
    setConversation(null); setMessages([]); setPending(null); setCheckout(false); setPage('chat');
    setDraft(''); setError(''); setNotice(''); setSidebar(false);
  }

  function openConversation(id: string) {
    void run(async () => {
      const detail = await json<Detail>(api, conversationPath(id));
      setConversation(id); setMessages(detail.messages); setPending(detail.pending_approval); setCheckout(false); setPage('chat'); setSidebar(false);
    });
  }

  function changeCart(path: string, method: string, data?: unknown) {
    if (!token) { onAuth(); return; }
    void run(async () => {
      setCart(await json<Cart>(api, path, method, data));
      setPending(null); setCheckout(false); setNotice('Cart updated.');
    });
  }
  const addDish = (dish: Dish) => changeCart('/api/cart/items', 'POST', { dish_id: dish.id, quantity: 1 });

  function discover(filters: URLSearchParams, dishes: boolean) {
    void run(async () => {
      setCatalogLoading(true);
      try {
        const result = dishes ? { dishes: await json<Dish[]>(api, `/api/dishes?${filters}`) }
          : { restaurants: await json<Restaurant[]>(api, `/api/restaurants?${filters}`) };
        setMenu(null);
        setCatalog(result);
      } finally { setCatalogLoading(false); }
    });
  }
  function openMenu(restaurant: Restaurant) {
    void run(async () => {
      const result = await json<{ dishes: Dish[] }>(api, `/api/restaurants/${encodeURIComponent(restaurant.id)}/menu`);
      setMenu(restaurant); setCatalog(result); setPage('catalog');
    });
  }

  async function listOrders(offset = 0) {
    const rows = await json<Order[]>(api, `/api/orders?limit=20&offset=${offset}`);
    setOrders(previous => [...new Map([...(offset ? previous : []), ...rows].map(row => [row.order_id, row])).values()]);
    setOrderMore(rows.length === 20);
  }
  const trackPath = (id: string) => `/api/orders/${encodeURIComponent(id)}/track`;
  function trackOrder(id: string) {
    if (!token) { onAuth(); return; }
    void run(async () => {
      const selected = await json<Order>(api, trackPath(id));
      setOrder(selected); setPage('orders'); await listOrders();
    });
  }
  useEffect(() => {
    if (page !== 'orders' || !order || ['delivered', 'cancelled'].includes(order.status)) return;
    const id = order.order_id;
    let active = true;
    const timer = setInterval(() => {
      if (!lock.current) void json<Order>(api, trackPath(id)).then(next => { if (active) setOrder(next); }).catch(() => undefined);
    }, 15000);
    return () => { active = false; clearInterval(timer); };
  }, [api, page, order?.order_id, order?.status]);

  function navigate(next: Page) {
    if (busy) return;
    setSidebar(false);
    if ((next === 'orders' || next === 'profile') && !token) { onAuth(); return; }
    setPage(next); setError(''); setNotice('');
    if (next === 'orders') void run(() => listOrders());
    if (next === 'profile') void run(async () => setProfile(await json<Profile>(api, '/api/profile')));
  }

  const quote = activeQuote(messages, pending);
  function decide(decision: 'approve' | 'decline', typedReply?: string) {
    if (!conversation || !pending || !quote || pending.confirmation_id !== quote.confirmation_id || Date.parse(pending.expires_at) <= Date.now()) return;
    void run(async () => {
      if (typedReply) setDraft('');
      const controller = new AbortController(); stream.current = controller;
      const previous: Message[] = [...messages, { role: 'user', text: typedReply ?? (decision === 'approve' ? 'I approve this quote.' : 'I decline this quote.') }];
      const assistant: Message = { role: 'assistant', text: '', trace: [] };
      setMessages([...previous, assistant]);
      let finished = false;
      try {
        const response = await api(`${conversationPath(conversation)}/approval`, {
          method: 'POST', signal: AbortSignal.any([controller.signal, AbortSignal.timeout(95_000)]), body: JSON.stringify({ confirmation_id: pending.confirmation_id,
            challenge_id: pending.challenge_id, decision, message: typedReply, stream: true }),
        });
        await readEvents(response, event => {
          if (!mounted.current) return;
          updateActivity(assistant, event);
          if (event.event === 'message') {
            const result = event.data as Turn;
            Object.assign(assistant, result); finished = true;
            setPending(result.pending_approval);
            if (!result.pending_approval) setCheckout(false);
            if (result.code) setError(result.text);
            if (result.order) setNotice('Order placed. You can track it in Orders.');
          }
          setMessages([...previous, { ...assistant }]);
        });
        if (!finished) throw new Error('The confirmation response was interrupted. Check Orders before retrying.');
      } catch (issue) {
        if (issue instanceof ApiRequestError || !await recoverSavedTurn(conversation, messages.length)) {
          if (mounted.current) setMessages(messages);
          throw issue;
        }
      } finally {
        stream.current = null;
        await refreshAfterTurn();
      }
    });
  }

  function submitMessage(event: FormEvent<HTMLFormElement>) { event.preventDefault(); send(draft); }
  const label = page === 'catalog' ? 'Explore' : page === 'orders' ? 'Orders' : page === 'profile' ? 'Your profile' : 'Genie chat';

  return <div className="app-shell">
    <a className="skip-link" href="#main-view">Skip to content</a>
    {sidebar && <button className="mobile-scrim" aria-label="Close navigation" onClick={() => setSidebar(false)} />}
    <aside className={`sidebar ${sidebar ? 'sidebar-open' : ''}`} aria-label="Workspace navigation">
      <button className="brand" onClick={() => navigate('chat')}><span className="brand-icon"><Sparkles size={23} /></span><strong>Twiggy<span> Genie</span></strong></button>
      <button className="new-chat" disabled={busy} onClick={newChat}><Plus size={20} /> New chat</button>
      <nav className="main-nav" aria-label="Main navigation">{tabs.map(({ id, label: name, icon: Icon }) => <button key={id}
        aria-current={page === id ? 'page' : undefined} className={page === id ? 'active' : ''} onClick={() => navigate(id)} disabled={busy}><Icon size={19} /> {name}</button>)}</nav>
      <section className="conversation-list" aria-label="Chat history"><h2>Recent chats</h2>
        {history.length ? history.map(row => <button key={row.conversation_id} title={dateTime(row.updated_at)} disabled={busy}
          className={row.conversation_id === conversation && page === 'chat' ? 'chosen' : ''} onClick={() => openConversation(row.conversation_id)}><MessageSquare size={15} /><span>{dateTime(row.updated_at)}</span></button>)
          : <p>{token ? 'New conversations appear here.' : 'Sign in to save your conversations.'}</p>}
        {historyMore && <button disabled={busy} onClick={() => void run(() => loadHistory(history.length))}>Older chats <ArrowRight size={14} /></button>}
        {!!history.length && <button className="history-clear" disabled={busy} onClick={() => setClearHistory(true)}>Clear chat history</button>}
      </section>
      <div className="sidebar-foot">{token ? <><button className="account-button" disabled={busy} onClick={() => navigate('profile')}><span className="letter-icon peach"><UserRound size={19} /></span><span><strong>{profile?.display_name || 'Your account'}</strong><small>Profile & preferences</small></span></button>
        <button className="icon-button" aria-label="Sign out" onClick={onLogout}><LogOut size={18} /></button></>
        : <button className="account-button" onClick={() => onAuth(draft)}><span className="letter-icon peach"><LogIn size={18} /></span><span><strong>Sign in</strong><small>Manage your account</small></span></button>}</div>
    </aside>
    <div className="workspace"><header className="topbar"><div className="topbar-title"><button className="icon-button hamburger" aria-label="Open navigation" onClick={() => setSidebar(true)}><Menu size={22} /></button>
      <span className="topbar-genie"><Sparkles size={17} /></span><strong>{label}</strong></div><div className="header-actions">
      {token ? <button className="location" disabled={busy} onClick={() => navigate('profile')}><MapPin size={16} /> <span>{profile?.city || 'Set delivery city'}</span></button>
        : <button className="secondary compact" onClick={() => onAuth(draft)}>Sign in</button>}
      <button className="icon-button mobile-cart" aria-label="Jump to shopping cart" onClick={() => { const panel = document.getElementById('cart-panel'); panel?.focus({ preventScroll: true }); panel?.scrollIntoView({ block: 'start' }); }}><ShoppingBag size={21} /></button>
    </div></header>
    <div className="workspace-columns"><main className="main-view" id="main-view">
      <div className="main-content">
      {(error || notice) && <div className={`banner ${error ? 'error' : ''}`} role={error ? 'alert' : 'status'}>
        <span>{error || notice}</span><button className="icon-button" aria-label="Dismiss message" onClick={() => { setError(''); setNotice(''); }}><X size={17} /></button>
      </div>}
      {page === 'chat' && (!messages.length ? <Welcome onPrompt={value => { setDraft(value); entry.current?.focus(); }} onOrders={() => navigate('orders')} />
        : <ChatMessages messages={messages} busy={busy} onMenu={openMenu} onTrack={trackOrder} api={api}
          onAdd={(dish, quantity) => send(`Add ${quantity} ${dish.id} from ${dish.restaurant_id}`)}
          onMore={() => send('Show more food options')}
          pending={pending} budget={profile?.default_budget ?? null} onDecision={decide}
          onDelivery={delivery => send('Confirm my order', false, delivery)} />)}
      {page === 'chat' && quote && <button className="secondary" disabled={busy} onClick={() => setCheckout(true)}>Open order preview <ArrowRight size={16} /></button>}
      {page === 'catalog' && <><h1>Explore food</h1><SearchForm onSearch={discover} busy={busy} budget={profile?.default_budget} />
        {catalogLoading && <p role="status" className="empty-inline">Searching the catalog…</p>}
        <div aria-busy={catalogLoading}>
          {!catalogLoading && menu && <h2 className="menu-heading">{menu.name} menu</h2>}
          {!catalogLoading && catalog && !(catalog.restaurants?.length || catalog.dishes?.length) && <p className="empty-inline">No matches. Try different catalog filters.</p>}
          {!catalogLoading && catalog && <CatalogCards {...catalog} onMenu={openMenu} onAdd={addDish} busy={busy} />}
        </div></>}
      {page === 'profile' && <><h1>Your profile</h1>{profile && <ProfileForm key={JSON.stringify(profile)} profile={profile} busy={busy} onSave={values => void run(async () => {
        setProfile(await json<Profile>(api, '/api/profile', 'PUT', values)); setPending(null); await refreshCart(); setNotice('Profile saved.');
      })} />}</>}
      {page === 'orders' && <><h1>Your orders</h1><OrderHistory orders={orders} selected={order} onTrack={trackOrder} busy={busy}
        refresh={() => void run(async () => { await listOrders(); if (order) setOrder(await json<Order>(api, trackPath(order.order_id))); })}
        onCancel={(selected, reason) => void run(async () => {
          setOrder(await json<Order>(api, `/api/orders/${encodeURIComponent(selected.order_id)}/cancel`, 'POST', { reason })); await listOrders(); setNotice('Order cancelled.');
        })} />{orderMore && <button className="secondary" onClick={() => void run(() => listOrders(orders.length))}>Load older orders</button>}</>}
      </div>
      {page === 'chat' && <div className="composer-wrap"><form className="composer" onSubmit={submitMessage}>
        <Sparkles size={20} className="composer-icon" /><textarea ref={entry} aria-label="Message Genie" rows={1} maxLength={4000} value={draft}
          placeholder="Ask Genie for something delicious…" onChange={event => setDraft(event.target.value)}
          onKeyDown={event => { if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) { event.preventDefault(); send(draft); } }} />
        <button className="send" type="submit" aria-label="Send message" disabled={busy || !draft.trim()}><ArrowUp size={21} /></button>
      </form><p>Genie uses live menus. Always review your order before approving.</p></div>}
    </main>
    <CartPanel cart={cart} budget={profile?.default_budget ?? null} busy={busy} onBrowse={() => navigate('catalog')}
      onQuantity={(id, quantity) => changeCart(`/api/cart/items/${encodeURIComponent(id)}`, 'PUT', { quantity })}
      onRemove={id => changeCart(`/api/cart/items/${encodeURIComponent(id)}`, 'DELETE')}
      onClear={() => changeCart('/api/cart', 'DELETE')} onCheckout={() => send('Preview my order', true)} />
    </div></div>
    {checkout && quote && pending && <Dialog title={pending.stage === 2 ? 'Confirm your total again' : 'Review your order'} onClose={() => { if (!busy) setCheckout(false); }}>
      {error && <p className="error-text" role="alert">{error}</p>}
      {busy && !!messages.at(-1)?.trace?.length && <ToolTrace traces={messages.at(-1)!.trace!} />}
      <Checkout quote={quote as Quote} pending={pending} budget={profile?.default_budget ?? null} busy={busy} onDecision={decide} />
    </Dialog>}
    {clearHistory && <Dialog title="Clear chat history?" onClose={() => { if (!busy) setClearHistory(false); }}>
      <p className="muted">This permanently deletes your saved conversations.</p>
      {error && <p className="error-text" role="alert">{error}</p>}
      <div className="actions"><button className="secondary" disabled={busy} onClick={() => setClearHistory(false)}>Keep conversations</button>
        <button className="primary" disabled={busy} onClick={() => void run(async () => {
          await api('/api/agent/conversations', { method: 'DELETE' });
          setHistory([]); setHistoryMore(false); setSidebar(false); setClearHistory(false);
          setConversation(null); setMessages([]); setPending(null); setCheckout(false); setPage('chat'); setNotice('Chat history cleared.');
        })}>Delete conversations</button></div>
    </Dialog>}
  </div>;
}

function App() {
  const [token, setToken] = useState<string | null>(() => sessionStorage.getItem(STORAGE));
  const [auth, setAuth] = useState<AuthMode | null>(null);
  const [expired, setExpired] = useState(false);
  const draft = useRef('');
  const current = useRef(token);
  const logout = useCallback(() => {
    if (!current.current) return;
    current.current = null; sessionStorage.removeItem(STORAGE); draft.current = ''; setToken(null); setExpired(true);
  }, []);
  return <><Workspace key={token ? 'signed-in' : 'guest'} token={token} expired={expired} onLogout={logout} initialDraft={draft.current}
    onAuth={value => { draft.current = value ?? ''; setExpired(false); setAuth('login'); }} />
    {auth && <AuthDialog mode={auth} setMode={setAuth} onClose={() => setAuth(null)} onLogin={value => {
      sessionStorage.setItem(STORAGE, value); current.current = value; setToken(value); setExpired(false); setAuth(null);
    }} />}</>;
}

createRoot(document.getElementById('root')!).render(<App />);
