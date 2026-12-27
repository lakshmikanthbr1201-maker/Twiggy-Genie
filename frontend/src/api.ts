export type FoodProfile = { gender: string | null; diet: string | null; allergens: string[]; other_allergies: string[];
  allergy_information_status: 'not_provided' | 'no_known' | 'reported'; preferred_cuisines: string[];
  preferred_food_categories: string[]; spice_preference: string | null };
export type Profile = FoodProfile & { use_order_history: boolean; display_name: string | null; first_name: string | null; last_name: string | null; city: string | null;
  delivery_address: string | null; default_budget: string | null; latitude: number | null; longitude: number | null };
export type Restaurant = { id: string; name: string; city: string; cuisine: string; is_open: boolean;
  open_hours: string; rating?: number; price_band?: number; delivery_eta_minutes?: number | null };
export type Dish = { id: string; restaurant_id: string; name: string; price: string; veg_type: string;
  spice_level: number; prep_minutes: number; delivery_eta_minutes: number | null; is_orderable: boolean;
  allergens?: string[]; restaurant_name?: string; restaurant_city?: string; recommendation_reason?: string | null };
export type CartLine = { item_id: string; name: string; quantity: number; item_total: string; is_available: boolean;
  matches_profile: boolean; allergen_data_available?: boolean | null };
export type Cart = { restaurants: Restaurant[]; items: CartLine[]; item_count: number; subtotal: string; estimated_total: string };
export type Line = { dish_id: string; name: string; quantity: number; unit_price: string; item_total: string };
export type Quote = { confirmation_id: string; expires_at: string; restaurant: Restaurant; items: Line[];
  delivery_address: string; delivery_eta_minutes: number | null; subtotal: string; total_payable: string };
export type Pending = { confirmation_id: string; challenge_id: string; stage: 1 | 2; expires_at: string; requires_second: boolean };
export type Trace = { tool: string; input?: Record<string, unknown>; status?: 'ok' | 'error'; code?: string;
  result?: Record<string, unknown> };
export type Message = { role: 'user' | 'assistant'; text: string; trace?: Trace[]; code?: string | null; profile_updated?: boolean;
  preview?: Quote | null; order?: { order_id: string } | null; dishes?: Dish[]; cart?: Cart | null; has_more_dishes?: boolean };
export type Conversation = { conversation_id: string; updated_at: string };
export type Detail = Conversation & { messages: Message[]; pending_approval: Pending | null };
export type Turn = Omit<Message, 'role'> & { conversation_id: string; pending_approval: Pending | null };
export type StatusEvent = { new_status: string; changed_at: string; reason?: string | null };
export type Order = { order_id: string; status: string; created_at: string; delivery_address: string; total_payable: string;
  restaurant: Restaurant | null; items: Line[]; status_history: StatusEvent[]; delivery_eta_minutes: number | null; payment_status: 'not_collected';
  confirmed_at?: string | null; estimated_preparation_minutes?: number | null; estimated_packing_at?: string | null;
  estimated_arrival_at?: string | null; arrival_source?: 'checkout_estimate' | 'operator_update' | null;
  delivered_at?: string | null; last_updated_at?: string | null };

export const conversationPath = (id: string) => `/api/agent/conversations/${encodeURIComponent(id)}`;

export function apiOrigin(value?: string) {
  if (!value?.trim()) return '';
  const url = new URL(value.trim());
  if (url.protocol !== 'https:' || url.username || url.password || url.pathname !== '/' || url.search || url.hash) {
    throw new Error('VITE_API_BASE_URL must be an HTTPS origin.');
  }
  return url.origin;
}

const backendOrigin = apiOrigin(import.meta.env?.VITE_API_BASE_URL);

export class ApiRequestError extends Error {
  readonly fields: readonly string[];
  readonly code?: string;

  constructor(message: string, fields: readonly string[], code?: string) {
    super(message);
    this.fields = fields;
    this.code = code;
  }
}

export function makeApi(token: string | null, onExpired: () => void) {
  return async (path: string, options: RequestInit = {}) => {
    const headers = new Headers(options.headers);
    if (options.body) headers.set('Content-Type', 'application/json');
    if (token) headers.set('Authorization', `Bearer ${token}`);
    if (!path.startsWith('/api/')) throw new Error('Expected an application API path.');
    const timeout = backendOrigin ? 75_000 : 12_000;
    const response = await fetch(`${backendOrigin}${path}`, { ...options, headers, signal: options.signal ?? AbortSignal.timeout(timeout) });
    if (!response.ok) {
      if (response.status === 401 && token) onExpired();
      const body = await response.json().catch(() => ({}));
      const error = body.error;
      const fields: string[] = Array.isArray(error?.fields) ? error.fields : [];
      const suffix = fields.length ? ` (${fields.join(', ')})` : '';
      throw new ApiRequestError(`${error?.message || 'The request could not be completed.'}${suffix}`, fields, error?.code);
    }
    return response;
  };
}

export function json<T>(api: ReturnType<typeof makeApi>, path: string, method = 'GET', data?: unknown, signal?: AbortSignal): Promise<T> {
  return api(path, { method, body: data === undefined ? undefined : JSON.stringify(data), signal }).then(response => response.json());
}

export function activeQuote(messages: Message[], pending: Pending | null) {
  if (!pending || Date.parse(pending.expires_at) <= Date.now()) return null;
  return messages.findLast(message => message.preview?.confirmation_id === pending.confirmation_id)?.preview ?? null;
}

export function quoteReply(text: string, messages: Message[], pending: Pending | null) {
  const last = messages.at(-1);
  const quote = activeQuote(messages, pending);
  if (!quote || last?.role !== 'assistant' || last.preview?.confirmation_id !== quote.confirmation_id) return null;
  const reply = text.trim().toLowerCase().replace(/[.!?]+$/, '');
  if (/^(?:yes|yes,? please|confirm|confirm (?:my |the )?order|place (?:my |the )?order|place it|go ahead)$/.test(reply)) return 'approve';
  if (/^(?:no|no thanks|no, thanks|cancel|cancel checkout)$/.test(reply)) return 'decline';
  return null;
}
