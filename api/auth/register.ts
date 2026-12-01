import type { VercelRequest, VercelResponse } from '@vercel/node';
import { supabase } from '../lib/supabase.js';
import { cors } from '../lib/auth.js';
import {
  isSupabaseNetworkError,
  readLocalStore,
  writeLocalStore,
  formatLocalUserResponse,
  hashPassword,
} from '../../utils/localAuthStore.js';

export default async function handler(req: VercelRequest, res: VercelResponse) {
  cors(res);
  if (req.method === 'OPTIONS') return res.status(200).end();

  if (req.method !== 'POST') {
    return res.status(405).json({ status: 'error', message: 'Method not allowed' });
  }

  try {
    const { name, email, password, phone } = req.body || {};

    if (!email || !password) {
      return res.json({
        status: 'error',
        message: 'Email and password are required'
      });
    }

    const normalizedEmail = String(email).trim().toLowerCase();
    const displayName = String(name || normalizedEmail.split('@')[0]).trim();
    let supabaseNetworkFailed = false;

    try {
      const { data, error } = await supabase.auth.admin.createUser({
        email: normalizedEmail,
        password,
        email_confirm: true,
        user_metadata: { name: displayName, phone: phone || '' }
      });

      if (error) {
        if (isSupabaseNetworkError(error)) {
          supabaseNetworkFailed = true;
        } else {
          return res.json({ status: 'error', message: error.message });
        }
      } else if (data?.user) {
        const authUser = data.user;
        const { error: profileError } = await supabase
          .from('users')
          .insert([{
            id: authUser.id,
            name: displayName,
            email: normalizedEmail,
            password: 'managed_by_supabase_auth',
            monthly_income: 0,
            currency: 'INR'
          }]);

        if (profileError) {
          console.error('Profile creation error:', profileError);
        }

        return res.status(201).json({
          status: 'success',
          message: 'Account created successfully',
          data: { user: authUser }
        });
      }
    } catch (sbErr: any) {
      if (isSupabaseNetworkError(sbErr)) {
        supabaseNetworkFailed = true;
      } else {
        throw sbErr;
      }
    }

    if (supabaseNetworkFailed) {
      const store = readLocalStore();
      const existing = store.users.find((u) => u.email.toLowerCase() === normalizedEmail);
      if (existing) {
        return res.json({
          status: 'error',
          message: 'An account with this email already exists.'
        });
      }

      const hashedPassword = await hashPassword(password);
      const newUser = {
        id: String(Date.now()),
        name: displayName,
        email: normalizedEmail,
        phone: phone ? String(phone).trim() : '',
        password: hashedPassword,
        monthlyIncome: 50000,
        currency: '₹',
      };
      store.users.push(newUser);
      writeLocalStore(store);

      return res.status(201).json({
        status: 'success',
        message: 'Account created successfully',
        data: { user: formatLocalUserResponse(newUser) }
      });
    }
  } catch (error: any) {
    console.error('Registration error:', error);
    res.json({ status: 'error', message: error?.message || 'Registration failed' });
  }
}
