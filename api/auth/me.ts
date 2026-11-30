import type { VercelRequest, VercelResponse } from '@vercel/node';
import { getAuthClient } from '../lib/supabase';
import { cors } from '../lib/auth';

export default async function handler(req: VercelRequest, res: VercelResponse) {
  cors(res);
  if (req.method === 'OPTIONS') return res.status(200).end();

  if (req.method !== 'GET') {
    return res.status(405).json({ status: 'error', message: 'Method not allowed' });
  }

  try {
    const authHeader = req.headers.authorization;
    if (!authHeader) {
      return res.status(401).json({ status: 'error', message: 'Authorization required' });
    }

    const token = authHeader.replace('Bearer ', '');
    const { data: { user }, error } = await getAuthClient().auth.getUser(token);

    if (error || !user) {
      return res.status(401).json({ status: 'error', message: 'Invalid token' });
    }

    res.json({ status: 'success', data: { user } });
  } catch (error) {
    console.error('Get user error:', error);
    res.status(500).json({ status: 'error', message: 'Failed to get user' });
  }
}
