// Unhandled SvelteKit client error reporting (MSG-003).
import { reportClientError } from '#lib/api/client.ts';

export function handleError({ error, message }: { error: unknown; message: string }): {
	message: string;
} {
	const detail = error instanceof Error ? `${error.name}: ${error.message}` : message;
	void reportClientError(`Unhandled client error: ${detail}`);
	return { message };
}
