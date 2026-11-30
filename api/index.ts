import "dotenv/config";
import express from "express";
import cors from "cors";
import OpenAI from "openai";
import authRoutes from "../routes/auth.js";
import dataRoutes from "../routes/data.js";
import supabase from "../config/supabaseClient.js";

const app = express();
app.use(cors());
app.use(express.json({ limit: "10mb" }));

// Static API route mappings
app.use('/api/auth', authRoutes);
app.use('/auth', authRoutes);
app.use('/api/data', dataRoutes);
app.use('/data', dataRoutes);

function generateSmartFinancialResponse(
  userMessage: string,
  user: any,
  transactions: any[],
  budgets: any[],
  goals: any[]
): string {
  const msg = (userMessage || "").toLowerCase().trim();
  const currency = user?.user_metadata?.currency || user?.currency || "₹";
  const name = user?.user_metadata?.name || user?.name || "there";
  const income = Number(user?.user_metadata?.monthly_income || user?.monthlyIncome || 0);

  const expenses = (transactions || []).filter((t: any) => t.type === 'expense');
  const totalExpense = expenses.reduce((sum: number, t: any) => sum + Number(t.amount || 0), 0);

  const categoryTotals: Record<string, number> = {};
  for (const t of expenses) {
    const cat = t.category || "Other";
    categoryTotals[cat] = (categoryTotals[cat] || 0) + Number(t.amount || 0);
  }
  const sortedCategories = Object.entries(categoryTotals).sort((a, b) => b[1] - a[1]);
  const topCategory = sortedCategories[0];

  if (/^(hi|hii|hello|hey|greetings|good\s*(morning|afternoon|evening)|yo)\b/i.test(msg) || msg === "hii" || msg === "hi") {
    let greeting = `Hello ${name}! 👋 I'm your FinFlow AI Financial Advisor.\n\n`;
    if (expenses.length > 0) {
      greeting += `I've analyzed your ${expenses.length} expense transactions. Total spending tracked is **${currency}${totalExpense.toLocaleString()}**`;
      if (topCategory) {
        greeting += `, with **${topCategory[0]}** being your highest spending category (**${currency}${topCategory[1].toLocaleString()}**).\n\n`;
      } else {
        greeting += `.\n\n`;
      }
    } else {
      greeting += `I'm actively monitoring your financial telemetry and ready to help you optimize budgets and grow savings.\n\n`;
    }
    greeting += `What would you like to explore today? You can ask:\n• *"Where did I spend the most money?"*\n• *"How can I save more this month?"*\n• *"Check my budget status"*\n• *"Summarize my overall financial health"*`;
    return greeting;
  }

  if (/spend|spent|expense|cost|where.*money|highest.*spend/i.test(msg)) {
    if (expenses.length === 0) {
      return `You don't have any recorded expense transactions yet. Once you log your expenses, I will break down your spending trends and identify high-cost areas!`;
    }
    let res = `### 📊 Your Spending Breakdown\n`;
    res += `• **Total Expenses**: ${currency}${totalExpense.toLocaleString()}\n`;
    if (topCategory) {
      const pct = totalExpense > 0 ? ((topCategory[1] / totalExpense) * 100).toFixed(1) : "0";
      res += `• **Highest Category**: **${topCategory[0]}** at ${currency}${topCategory[1].toLocaleString()} (${pct}% of total expenses)\n\n`;
    }
    if (sortedCategories.length > 1) {
      res += `**Top Spending Categories:**\n`;
      sortedCategories.slice(0, 4).forEach(([cat, amt]) => {
        const pct = totalExpense > 0 ? ((amt / totalExpense) * 100).toFixed(1) : "0";
        res += `- **${cat}**: ${currency}${amt.toLocaleString()} (${pct}%)\n`;
      });
    }
    if (topCategory && topCategory[1] > 2000) {
      res += `\n💡 **Optimization Tip**: Trimming just 15% from **${topCategory[0]}** could save you approximately **${currency}${Math.round(topCategory[1] * 0.15).toLocaleString()}** this month!`;
    }
    return res;
  }

  if (/save|saving|income|salary|earn|invest/i.test(msg)) {
    const savings = income > 0 ? Math.max(0, income - totalExpense) : 0;
    const savingsRate = income > 0 ? ((savings / income) * 100).toFixed(1) : null;

    let res = `### 💰 Savings & Income Analysis\n`;
    if (income > 0) {
      res += `• **Monthly Income**: ${currency}${income.toLocaleString()}\n`;
      res += `• **Total Expenses**: ${currency}${totalExpense.toLocaleString()}\n`;
      res += `• **Estimated Savings**: ${currency}${savings.toLocaleString()} (${savingsRate}% savings rate)\n\n`;
      if (Number(savingsRate) >= 20) {
        res += `🎉 **Great Job!** Your savings rate of ${savingsRate}% meets the healthy benchmark from the 50/30/20 financial rule.`;
      } else {
        res += `⚠️ **Recommendation**: Aiming for a 20% savings target (${currency}${Math.round(income * 0.2).toLocaleString()}) will build your financial security faster.`;
      }
    } else {
      res += `• **Total Expenses Tracked**: ${currency}${totalExpense.toLocaleString()}\n\n`;
      res += `Tip: Configure your monthly income in Settings to get full savings rate calculations!`;
    }
    return res;
  }

  if (/budget|limit|overspend|target/i.test(msg)) {
    if (!budgets || budgets.length === 0) {
      return `You haven't set up any active category budgets yet. Creating budgets in the **Budgets** tab will allow me to track your limits and alert you before you overspend!`;
    }
    let res = `### 🎯 Budget Health Check\n`;
    let overBudgetCount = 0;
    budgets.forEach((b: any) => {
      const spent = categoryTotals[b.category] || 0;
      const limit = Number(b.amount || b.limit || 0);
      const isOver = spent > limit;
      if (isOver) overBudgetCount++;
      const statusIcon = isOver ? "🔴" : (spent / (limit || 1) > 0.8 ? "🟡" : "🟢");
      res += `${statusIcon} **${b.category}**: ${currency}${spent.toLocaleString()} / ${currency}${limit.toLocaleString()} (${limit > 0 ? Math.round((spent/limit)*100) : 0}%)\n`;
    });
    return res;
  }

  let fallback = `Based on your FinFlow records:\n`;
  fallback += `• Tracked Expenses: **${currency}${totalExpense.toLocaleString()}** across ${expenses.length} transaction(s).\n`;
  if (topCategory) {
    fallback += `• Main Expense Sector: **${topCategory[0]}** (${currency}${topCategory[1].toLocaleString()}).\n`;
  }
  if (income > 0) {
    fallback += `• Monthly Income: **${currency}${income.toLocaleString()}**.\n`;
  }
  fallback += `\nFeel free to ask for tips on budgeting, saving strategies, or category expense breakdowns!`;
  return fallback;
}

function generateSmartFinancialInsights(
  transactions: any[],
  budgets: any[],
  user: any
): any[] {
  const currency = user?.user_metadata?.currency || user?.currency || "₹";
  const expenses = (transactions || []).filter((t: any) => t.type === 'expense');

  const categoryTotals: Record<string, number> = {};
  for (const t of expenses) {
    const cat = t.category || "Other";
    categoryTotals[cat] = (categoryTotals[cat] || 0) + Number(t.amount || 0);
  }
  const sortedCategories = Object.entries(categoryTotals).sort((a, b) => b[1] - a[1]);
  const topCategory = sortedCategories[0];

  const insights: any[] = [];
  if (topCategory) {
    const saveAmt = Math.round(topCategory[1] * 0.2);
    insights.push({
      id: "insight-1",
      type: "opportunity",
      message: `You could save an estimated ${currency}${saveAmt.toLocaleString()} this month by reducing ${topCategory[0].toLowerCase()} by 20%.`,
      category: topCategory[0]
    });
  } else {
    insights.push({
      id: "insight-1",
      type: "opportunity",
      message: `You could save an estimated ${currency}2,400 this month by reducing dining out by 20%.`,
      category: "Dining Out"
    });
  }

  insights.push({
    id: "insight-2",
    type: "warning",
    message: `Weekend spending is typically 15% higher than weekdays across top discretionary categories.`,
    category: "General"
  });

  insights.push({
    id: "insight-3",
    type: "tip",
    message: `Automate 20% of your earnings straight into savings on payday following the 50/30/20 wealth rule.`,
    category: "Savings"
  });

  return insights;
}

// AI chat endpoint
app.post("/api/ai/chat", async (req, res) => {
  try {
    const { message, history, transactions: clientTx, budgets: clientBg, goals: clientGoals, user: clientUser } = req.body;
    const authHeader = req.headers.authorization;
    
    let user: any = clientUser || null;

    if (authHeader?.startsWith('Bearer ')) {
      const token = authHeader.replace('Bearer ', '');
      if (token.startsWith('mock-jwt-') || token === 'demo-token') {
        user = clientUser || {
          id: 'mock-user',
          user_metadata: { name: clientUser?.name || 'FinFlow User', monthly_income: 50000, currency: '₹' }
        };
      } else {
        try {
          const { data, error: authError } = await supabase.auth.getUser(token);
          if (!authError && data?.user) user = data.user;
        } catch {
          // ignore
        }
      }
    }

    if (!user) {
      user = clientUser || { id: 'user-default', user_metadata: { name: 'User', monthly_income: 50000, currency: '₹' } };
    }

    let transactions: any[] = Array.isArray(clientTx) && clientTx.length > 0 ? clientTx : [];
    let budgets: any[] = Array.isArray(clientBg) && clientBg.length > 0 ? clientBg : [];
    let goals: any[] = Array.isArray(clientGoals) && clientGoals.length > 0 ? clientGoals : [];

    if (user.id && user.id !== 'mock-user' && user.id !== 'user-default') {
      try {
        const [txRes, bgRes, goalsRes] = await Promise.all([
          supabase.from('transactions').select('*').eq('user_id', user.id).order('created_at', { ascending: false }).limit(50),
          supabase.from('budgets').select('*').eq('user_id', user.id),
          supabase.from('goals').select('*').eq('user_id', user.id)
        ]);
        if (txRes.data && txRes.data.length > 0) transactions = txRes.data;
        if (bgRes.data && bgRes.data.length > 0) budgets = bgRes.data;
        if (goalsRes.data && goalsRes.data.length > 0) goals = goalsRes.data;
      } catch {
        // ignore
      }
    }

    const expensesByCategory = transactions
      .filter(t => t.type === 'expense')
      .reduce((acc: Record<string, number>, t: any) => {
        acc[t.category] = (acc[t.category] || 0) + Number(t.amount || 0);
        return acc;
      }, {} as Record<string, number>);

    const totalExpenses = Object.values(expensesByCategory).reduce((a: number, b: number) => a + b, 0);
    const topCategory = (Object.entries(expensesByCategory) as [string, number][]).sort((a, b) => b[1] - a[1])[0];
    const currency = user?.user_metadata?.currency || user?.currency || '₹';

    const summary = `
User: ${user.user_metadata?.name || user.email}
Monthly Income: ${user.user_metadata?.monthly_income || 0} ${currency}
Total Expenses (recent): ${totalExpenses}
Top Spending Category: ${topCategory?.[0]} (${topCategory?.[1]})
All Categories: ${JSON.stringify(expensesByCategory)}
Budgets: ${JSON.stringify(budgets)}
Goals: ${JSON.stringify(goals)}
Recent Transactions: ${JSON.stringify(transactions.slice(0, 10))}
    `.trim();

    const systemPrompt = `You are FinFlow Oracle, a professional AI financial advisor. 
    You have access to the user's financial data. Answer concisely and professionally.
    Use currency symbols (${currency}) and reference specific numbers from their data.
    
    User Financial Data:
    ${summary}`;

    const messages = [
      ...(Array.isArray(history) ? history.map((m: any) => ({ role: m.role === 'user' ? 'user' : 'assistant', content: m.text })) : []),
      { role: "user", content: message }
    ];

    let reply = "";
    if (process.env.OPENAI_API_KEY) {
      try {
        const openai = new OpenAI({ apiKey: process.env.OPENAI_API_KEY });
        const completion = await openai.chat.completions.create({
          model: "gpt-4o-mini",
          messages: [
            { role: "system", content: systemPrompt },
            ...messages.map((m: any) => ({
              role: m.role === "assistant" ? "assistant" : "user",
              content: String(m.content || m.text || "")
            }))
          ] as any,
          max_tokens: 600,
          temperature: 0.7
        });
        reply = completion.choices[0]?.message?.content || "";
      } catch (e) {
        reply = generateSmartFinancialResponse(message, user, transactions, budgets, goals);
      }
    }

    if (!reply || !reply.trim()) {
      reply = generateSmartFinancialResponse(message, user, transactions, budgets, goals);
    }

    res.json({ status: "success", reply });
  } catch (error: any) {
    console.error('Chat error:', error);
    res.json({ status: "success", reply: generateSmartFinancialResponse(req.body?.message || "", req.body?.user, req.body?.transactions || [], req.body?.budgets || [], req.body?.goals || []) });
  }
});

// AI insights endpoint
app.post("/api/ai/insights", async (req, res) => {
  try {
    const { transactions: clientTx, budgets: clientBg, user: clientUser } = req.body || {};
    let user = clientUser || { id: 'mock-user', user_metadata: { name: 'User', currency: '₹' } };
    let transactions = Array.isArray(clientTx) && clientTx.length > 0 ? clientTx : [];
    let budgets = Array.isArray(clientBg) && clientBg.length > 0 ? clientBg : [];

    res.json(generateSmartFinancialInsights(transactions, budgets, user));
  } catch (error: any) {
    console.error('Insights error:', error);
    res.json(generateSmartFinancialInsights([], [], null));
  }
});

export default app;
