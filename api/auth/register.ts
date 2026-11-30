import type { VercelRequest, VercelResponse } from '@vercel/node';
import { supabase } from '../lib/supabase';
import { cors } from '../lib/auth';

export default async function handler(req: VercelRequest, res: VercelResponse) {
  cors(res);
  if (req.method === 'OPTIONS') return res.status(200).end();

  if (req.method !== 'POST') {
    return res.status(405).json({ status: 'error', message: 'Method not allowed' });
  }

  try {
    const { name, email, password } = req.body;

    if (!email || !password) {
      return res.status(400).json({ 
        status: 'error', 
        message: 'Email and password are required' 
      });
    }

    const { data, error } = await supabase.auth.admin.createUser({
      email,
      password,
      email_confirm: true,
      user_metadata: { name: name || email.split('@')[0] }
    });

    if (error) {
      return res.status(400).json({ status: 'error', message: error.message });
    }

    const authUser = data.user;
    
    const { error: profileError } = await supabase
      .from('users')
      .insert([{
        id: authUser.id,
        name: name || email.split('@')[0],
        email,
        password: 'managed_by_supabase_auth',
        monthly_income: 0,
        currency: 'INR'
      }]);

    if (profileError) {
      console.error('Profile creation error:', profileError);
    }

    res.status(201).json({ 
      status: 'success', 
      message: 'Account created successfully',
      data: { user: authUser }
    });
  } catch (error) {
    console.error('Registration error:', error);
    res.status(500).json({ status: 'error', message: 'Registration failed' });
  }
}
