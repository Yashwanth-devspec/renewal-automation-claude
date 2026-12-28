export const json = (data: unknown, status = 200): Response => Response.json(data, { status });

export async function body<T = Record<string, unknown>>(req: Request): Promise<T> {
  try {
    return (await req.json()) as T;
  } catch {
    return {} as T;
  }
}

export const webhookUrl = (publicUrl: string, secret: string): string =>
  `${publicUrl.replace(/\/$/, '')}/sarvam/webhook?key=${encodeURIComponent(secret)}`;
