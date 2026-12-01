import type { VercelRequest, VercelResponse } from '@vercel/node';
import { getAuthClient } from '../lib/supabase.js';
import { cors } from '../lib/auth.js';
import {
  verifyLocalToken,
  readLocalStore,
  formatLocalUserResponse,
} from '../../utils/localAuthStore.js';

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
    const decoded = verifyLocalToken(token);
    if (decoded) {
      const store = readLocalStore();
      const localUser = store.users.find((u) => u.id === decoded.id);
      if (localUser) {
        return res.json({ status: 'success', data: { user: formatLocalUserResponse(localUser) } });
      }
    }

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
