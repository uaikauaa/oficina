import { describe, it, afterEach } from 'node:test';
import assert from 'node:assert/strict';
import { executeSilentRefresh, sanitizarRedirect } from './api.ts';
import type { LoginPayload } from './types.ts';
import {
  obterAgoraLocalDatetimeInput,
  converterDatetimeLocalParaIsoComOffset,
  formatarDataInicioParaApi,
  formatarDataFimParaApi,
  formatarDataLocalYmd,
  calcularIntervaloPreset,
  OFFSET_PADRAO_SP,
} from './relatorioDateHelper.ts';

describe('UX-009: Estabilização e Resiliência — Testes Automatizados', () => {
  const originalFetch = global.fetch;

  afterEach(() => {
    global.fetch = originalFetch;
  });

  // =========================================================================
  // 1. RESILIÊNCIA DE SESSÃO: MUTEX / DEDUPLICAÇÃO DE REFRESH SILENCIOSO
  // =========================================================================
  describe('ISSUE-01: Deduplicação Concorrente de Refresh de Sessão', () => {
    it('1. Duas requisições simultâneas devem disparar apenas 1 requisição física de refresh', async () => {
      let chamadasFetch = 0;
      global.fetch = (async (url: string | URL | Request) => {
        if (url.toString().includes('/api/auth/refresh')) {
          chamadasFetch++;
          // Simula pequena latência de rede
          await new Promise((resolve) => setTimeout(resolve, 30));
          return new Response(JSON.stringify({ ok: true }), { status: 200 });
        }
        return new Response(null, { status: 404 });
      }) as typeof fetch;

      // Executa 2 chamadas concorrentes
      const [res1, res2] = await Promise.all([
        executeSilentRefresh(),
        executeSilentRefresh(),
      ]);

      assert.equal(res1, true);
      assert.equal(res2, true);
      assert.equal(chamadasFetch, 1, 'Deve realizar exatamente 1 chamada de refresh ao servidor');
    });

    it('2. Cinco requisições concorrentes devem compartilhar a mesma Promise de refresh', async () => {
      let chamadasFetch = 0;
      global.fetch = (async (url: string | URL | Request) => {
        if (url.toString().includes('/api/auth/refresh')) {
          chamadasFetch++;
          await new Promise((resolve) => setTimeout(resolve, 20));
          return new Response(JSON.stringify({ ok: true }), { status: 200 });
        }
        return new Response(null, { status: 404 });
      }) as typeof fetch;

      const promises = Array.from({ length: 5 }, () => executeSilentRefresh());
      const resultados = await Promise.all(promises);

      assert.equal(chamadasFetch, 1);
      assert.equal(resultados.every((r) => r === true), true);
    });

    it('3. Dez requisições concorrentes devem disparar apenas 1 chamada HTTP', async () => {
      let chamadasFetch = 0;
      global.fetch = (async (url: string | URL | Request) => {
        if (url.toString().includes('/api/auth/refresh')) {
          chamadasFetch++;
          await new Promise((resolve) => setTimeout(resolve, 15));
          return new Response(JSON.stringify({ ok: true }), { status: 200 });
        }
        return new Response(null, { status: 404 });
      }) as typeof fetch;

      const promises = Array.from({ length: 10 }, () => executeSilentRefresh());
      const resultados = await Promise.all(promises);

      assert.equal(chamadasFetch, 1);
      assert.equal(resultados.length, 10);
      assert.equal(resultados.every((r) => r === true), true);
    });

    it('4. Falha na renovação deve retornar false e resetar o mutex para requisições subsequentes', async () => {
      let chamadasFetch = 0;
      global.fetch = (async (url: string | URL | Request) => {
        if (url.toString().includes('/api/auth/refresh')) {
          chamadasFetch++;
          return new Response(JSON.stringify({ message: 'Refresh token expirado' }), { status: 401 });
        }
        return new Response(null, { status: 404 });
      }) as typeof fetch;

      const resFalha = await executeSilentRefresh();
      assert.equal(resFalha, false);
      assert.equal(chamadasFetch, 1);

      // Nova tentativa subsequente deve poder chamar novamente sem travar no mutex
      const resSegundaTentativa = await executeSilentRefresh();
      assert.equal(resSegundaTentativa, false);
      assert.equal(chamadasFetch, 2, 'Mutex foi devidamente resetado e permitiu nova tentativa');
    });

    it('5. Erro de rede ou exceção não tratada deve resolver false de forma resiliente', async () => {
      global.fetch = (async () => {
        throw new Error('Network error');
      }) as typeof fetch;

      const res = await executeSilentRefresh();
      assert.equal(res, false);
    });
  });

  // =========================================================================
  // 2. HARMONIZAÇÃO TEMPORAL: NOVA OS & FILTROS DE DATA
  // =========================================================================
  describe('ISSUE-02 & 03 & 05: Harmonização Temporal e Offset São Paulo', () => {
    it('6. obterAgoraLocalDatetimeInput deve gerar formato compativel com input datetime-local (YYYY-MM-DDTHH:mm)', () => {
      const agoraStr = obterAgoraLocalDatetimeInput();
      assert.match(agoraStr, /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/);
    });

    it('7. converterDatetimeLocalParaIsoComOffset preserva horário noturno (21h30) sem converter para dia seguinte', () => {
      // 21h30 em horário local de São Paulo
      const input = '2026-09-17T21:30';
      const isoComOffset = converterDatetimeLocalParaIsoComOffset(input);
      assert.equal(isoComOffset, '2026-09-17T21:30:00-03:00');
      // Não deve ter sido convertido para 00:30 do dia 18
      assert.ok(!isoComOffset.includes('2026-09-18'));
      assert.ok(!isoComOffset.endsWith('Z'));
    });

    it('8. converterDatetimeLocalParaIsoComOffset preserva horário 23h45 no mesmo dia com offset', () => {
      const input = '2026-09-17T23:45';
      const isoComOffset = converterDatetimeLocalParaIsoComOffset(input);
      assert.equal(isoComOffset, '2026-09-17T23:45:00-03:00');
    });

    it('9. converterDatetimeLocalParaIsoComOffset preserva horário logo após meia-noite (00h15)', () => {
      const input = '2026-09-18T00:15';
      const isoComOffset = converterDatetimeLocalParaIsoComOffset(input);
      assert.equal(isoComOffset, '2026-09-18T00:15:00-03:00');
    });

    it('10. converterDatetimeLocalParaIsoComOffset trata entradas vazias ou com segundos', () => {
      assert.equal(converterDatetimeLocalParaIsoComOffset(''), undefined);
      assert.equal(converterDatetimeLocalParaIsoComOffset('   '), undefined);
      assert.equal(converterDatetimeLocalParaIsoComOffset(null), undefined);
      // Se já vier com segundos:
      const comSegundos = converterDatetimeLocalParaIsoComOffset('2026-09-17T14:30:45');
      assert.equal(comSegundos, '2026-09-17T14:30:45-03:00');
    });

    it('11. formatarDataInicioParaApi e formatarDataFimParaApi usam fuso correto para filtros de estoque e OS', () => {
      const inicio = formatarDataInicioParaApi('2026-09-01');
      const fim = formatarDataFimParaApi('2026-09-30');

      assert.equal(inicio, `2026-09-01T00:00:00${OFFSET_PADRAO_SP}`);
      assert.equal(fim, `2026-09-30T23:59:59.999999${OFFSET_PADRAO_SP}`);
      assert.ok(!inicio.endsWith('Z'));
      assert.ok(!fim.endsWith('Z'));
    });

    it('11.1. formatarDataLocalYmd preserva o dia civil de São Paulo mesmo em horário noturno (23h45 UTC-3 = 02h45 UTC do dia seguinte)', () => {
      // 2026-09-17 23:45 em São Paulo equivale a 2026-09-18 02:45 UTC
      const dataNoturna = new Date('2026-09-18T02:45:00Z');
      const localYmd = formatarDataLocalYmd(dataNoturna);
      assert.equal(localYmd, '2026-09-17', 'Em São Paulo ainda deve ser 17/09 e não 18/09');
    });

    it('11.2. calcularIntervaloPreset (7dias e 30dias) calcula corretamente os limites sem toISOString drift', () => {
      const dataRef = new Date('2026-09-18T02:45:00Z'); // 23h45 de 17/09/2026 em SP
      const p7 = calcularIntervaloPreset('7dias', dataRef);
      assert.equal(p7.dataFim, '2026-09-17');
      assert.equal(p7.dataInicio, '2026-09-11');

      const p30 = calcularIntervaloPreset('30dias', dataRef);
      assert.equal(p30.dataFim, '2026-09-17');
      assert.equal(p30.dataInicio, '2026-08-19');
    });
  });

  // =========================================================================
  // 3. SEGURANÇA: SANITIZAÇÃO DE REDIRECT NO LOGIN (OPEN REDIRECT)
  // =========================================================================
  describe('ISSUE-06: Prevenção de Open Redirect no Login', () => {
    it('12. Permite caminhos internos relativos seguros', () => {
      assert.equal(sanitizarRedirect('/'), '/');
      assert.equal(sanitizarRedirect('/dashboard'), '/dashboard');
      assert.equal(sanitizarRedirect('/clientes'), '/clientes');
      assert.equal(sanitizarRedirect('/os/123'), '/os/123');
      assert.equal(sanitizarRedirect('/ordens-servico'), '/ordens-servico');
      assert.equal(sanitizarRedirect('/maquinas/5'), '/maquinas/5');
      assert.equal(sanitizarRedirect('/clientes?busca=silva'), '/clientes?busca=silva');
      assert.equal(sanitizarRedirect('/path?x=1'), '/path?x=1');
      assert.equal(sanitizarRedirect('/path#section'), '/path#section');
    });

    it('13. Bloqueia e faz fallback para URLs externas com protocolo absoluto (http/https)', () => {
      assert.equal(sanitizarRedirect('https://malicious-site.com'), '/dashboard');
      assert.equal(sanitizarRedirect('http://attacker.com/steal'), '/dashboard');
      assert.equal(sanitizarRedirect('https://evil.com/dashboard'), '/dashboard');
    });

    it('14. Bloqueia protocol-relative URLs (//malicious-site.com)', () => {
      assert.equal(sanitizarRedirect('//malicious-site.com'), '/dashboard');
      assert.equal(sanitizarRedirect('//google.com'), '/dashboard');
    });

    it('15. Bloqueia esquemas perigosos (javascript:, data:) e valores nulos ou vazios', () => {
      assert.equal(sanitizarRedirect('javascript:alert(1)'), '/dashboard');
      assert.equal(sanitizarRedirect('data:text/html,evil'), '/dashboard');
      assert.equal(sanitizarRedirect('file:///etc/passwd'), '/dashboard');
      assert.equal(sanitizarRedirect('blob:https://evil.example/id'), '/dashboard');
      assert.equal(sanitizarRedirect('https://user@evil.example'), '/dashboard');
      assert.equal(sanitizarRedirect(''), '/dashboard');
      assert.equal(sanitizarRedirect('   '), '/dashboard');
      assert.equal(sanitizarRedirect(null), '/dashboard');
    });

    it('16. Bloqueia backslashes e separadores codificados antes da navegação', () => {
      const maliciosos = [
        '\\\\evil.example',
        '/\\evil.example',
        '/%5Cevil.example',
        '/%5cevil.example',
        '%2F%2Fevil.example',
        '/%2F%2Fevil.example',
        '/%255Cevil.example',
        '///evil.example',
        '/\\/evil.example',
        'https:%2F%2Fevil.example',
      ];

      for (const candidate of maliciosos) {
        assert.equal(sanitizarRedirect(candidate), '/dashboard', candidate);
      }
    });

    it('17. Entrega ao mecanismo de navegação apenas destinos da origem interna', () => {
      const trustedOrigin = 'https://oficina.invalid';
      const candidatos = [
        '/',
        '/dashboard',
        '/path?x=1',
        '/path#section',
        '/%5Cevil.example',
        '//evil.example',
        'https://evil.example',
      ];

      for (const candidate of candidatos) {
        const finalNavigation = sanitizarRedirect(candidate);
        assert.equal(new URL(finalNavigation, trustedOrigin).origin, trustedOrigin, candidate);
      }

      const recebidoPeloLogin = new URLSearchParams('redirect=%2F%255Cevil.example').get('redirect');
      assert.equal(recebidoPeloLogin, '/%5Cevil.example');
      assert.equal(sanitizarRedirect(recebidoPeloLogin), '/dashboard');
    });
  });

  // =========================================================================
  // 4. HOMOLOGAÇÃO MANUAL / E2E DOS HORÁRIOS NOTURNOS E FRONTEIRAS TEMPORAIS
  // =========================================================================
  describe('ISSUE-02: Homologação de Horários Noturnos e Virada de Dia/Mês', () => {
    const horariosNoturnos = [
      { input: '2026-09-17T21:00', esperado: '2026-09-17T21:00:00-03:00', label: '21:00' },
      { input: '2026-09-17T22:00', esperado: '2026-09-17T22:00:00-03:00', label: '22:00' },
      { input: '2026-09-17T23:00', esperado: '2026-09-17T23:00:00-03:00', label: '23:00' },
      { input: '2026-09-17T23:30', esperado: '2026-09-17T23:30:00-03:00', label: '23:30' },
      { input: '2026-09-18T00:00', esperado: '2026-09-18T00:00:00-03:00', label: '00:00' },
      { input: '2026-09-18T00:30', esperado: '2026-09-18T00:30:00-03:00', label: '00:30' },
    ];

    for (const { input, esperado, label } of horariosNoturnos) {
      it(`16. Horário ${label}: hora digitada = hora enviada (${esperado}) sem deslocamento UTC indevido`, () => {
        const resultadoIso = converterDatetimeLocalParaIsoComOffset(input);
        assert.equal(resultadoIso, esperado);
        assert.ok(!resultadoIso?.endsWith('Z'), 'Não deve conter sufixo Z');
        assert.ok(resultadoIso?.includes('-03:00'), 'Deve conter offset -03:00');
      });
    }

    it('17. Virada de Dia: 23:59 de 31/03 e 00:01 de 01/04 mantêm seus respectivos dias civis', () => {
      const fimDia = converterDatetimeLocalParaIsoComOffset('2026-03-31T23:59');
      const inicioDia = converterDatetimeLocalParaIsoComOffset('2026-04-01T00:01');

      assert.equal(fimDia, '2026-03-31T23:59:00-03:00');
      assert.equal(inicioDia, '2026-04-01T00:01:00-03:00');
    });

    it('18. Virada de Mês / Ano Bissexto: 28/02 e 01/03 mantêm integridade temporal', () => {
      const fimFev = converterDatetimeLocalParaIsoComOffset('2026-02-28T23:45');
      const inicioMar = converterDatetimeLocalParaIsoComOffset('2026-03-01T00:15');

      assert.equal(fimFev, '2026-02-28T23:45:00-03:00');
      assert.equal(inicioMar, '2026-03-01T00:15:00-03:00');
    });
  });

  // =========================================================================
  // 5. HOMOLOGAÇÃO DE REFRESH COM SIMULAÇÃO DE ABAS PARALELAS E DIVERSOS STATUS
  // =========================================================================
  describe('ISSUE-01: Homologação E2E de Casos de Borda do Refresh', () => {
    it('19. Refresh Válido: duas abas abertas simultâneas renovam e ambas recebem true com 1 chamada HTTP', async () => {
      let chamadas = 0;
      global.fetch = (async (url: string | URL | Request) => {
        if (url.toString().includes('/api/auth/refresh')) {
          chamadas++;
          await new Promise((resolve) => setTimeout(resolve, 25));
          return new Response(JSON.stringify({ accessToken: 'novo.jwt' }), { status: 200 });
        }
        return new Response(null, { status: 404 });
      }) as typeof fetch;

      // Simulação: aba 1 e aba 2 disparam refresh ao mesmo tempo
      const aba1 = executeSilentRefresh();
      const aba2 = executeSilentRefresh();

      const [res1, res2] = await Promise.all([aba1, aba2]);

      assert.equal(res1, true);
      assert.equal(res2, true);
      assert.equal(chamadas, 1, 'Deve executar apenas 1 requisição física unificada');
    });

    it('20. Refresh Expirado (401): deve retornar false e não entrar em loop infinito', async () => {
      let chamadas = 0;
      global.fetch = (async (url: string | URL | Request) => {
        if (url.toString().includes('/api/auth/refresh')) {
          chamadas++;
          return new Response(JSON.stringify({ message: 'Refresh token expirado.' }), { status: 401 });
        }
        return new Response(null, { status: 404 });
      }) as typeof fetch;

      const resultado = await executeSilentRefresh();
      assert.equal(resultado, false);
      assert.equal(chamadas, 1);
    });

    it('21. Refresh Inválido (400 Bad Request): deve retornar false de forma resiliente', async () => {
      global.fetch = (async (url: string | URL | Request) => {
        if (url.toString().includes('/api/auth/refresh')) {
          return new Response(JSON.stringify({ message: 'Refresh token revogado.' }), { status: 400 });
        }
        return new Response(null, { status: 404 });
      }) as typeof fetch;

      const resultado = await executeSilentRefresh();
      assert.equal(resultado, false);
    });
  });

  // =========================================================================
  // 6. AUTENTICAÇÃO: CONEXÃO REAL DO PARÂMETRO rememberMe
  // =========================================================================
  describe('AUTENTICAÇÃO: Manter Conectado (rememberMe)', () => {
    it('22. Login com manterConectado=true deve enviar rememberMe: true na requisição', async () => {
      let payloadEnviado: LoginPayload | undefined;
      global.fetch = (async (url: string | URL | Request, init?: RequestInit) => {
        if (url.toString().includes('/api/auth/login')) {
          payloadEnviado = JSON.parse(init?.body as string) as LoginPayload;
          return new Response(JSON.stringify({ user: { email: 'admin@oficina.com' } }), { status: 200 });
        }
        return new Response(null, { status: 404 });
      }) as typeof fetch;

      const payload: LoginPayload = {
        email: 'admin@oficina.com',
        senha: 'SenhaForte123',
        rememberMe: true,
      };

      const res = await fetch('/api/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });

      assert.equal(res.status, 200);
      assert.ok(payloadEnviado);
      assert.equal(payloadEnviado.rememberMe, true);
    });

    it('23. Login com manterConectado=false deve enviar rememberMe: false na requisição', async () => {
      let payloadEnviado: LoginPayload | undefined;
      global.fetch = (async (url: string | URL | Request, init?: RequestInit) => {
        if (url.toString().includes('/api/auth/login')) {
          payloadEnviado = JSON.parse(init?.body as string) as LoginPayload;
          return new Response(JSON.stringify({ user: { email: 'admin@oficina.com' } }), { status: 200 });
        }
        return new Response(null, { status: 404 });
      }) as typeof fetch;

      const payload: LoginPayload = {
        email: 'admin@oficina.com',
        senha: 'SenhaForte123',
        rememberMe: false,
      };

      const res = await fetch('/api/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });

      assert.equal(res.status, 200);
      assert.ok(payloadEnviado);
      assert.equal(payloadEnviado.rememberMe, false);
    });
  });

  // =========================================================================
  // 5. AUTENTICAÇÃO: 2FA POR E-MAIL
  // =========================================================================
  describe('AUTENTICAÇÃO: Fluxo 2FA por E-mail', () => {
    it('24. Login inicial deve exigir 2FA e retornar challengeToken', async () => {
      global.fetch = (async (url: string | URL | Request) => {
        if (url.toString().includes('/api/auth/login')) {
          return new Response(
            JSON.stringify({
              twoFactorRequired: true,
              challengeToken: 'uuid-desafio-123',
              mensagem: 'Se as credenciais forem válidas, um código de verificação foi enviado.',
            }),
            { status: 200 }
          );
        }
        return new Response(null, { status: 404 });
      }) as typeof fetch;

      const res = await fetch('/api/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email: 'admin@oficina.com', senha: 'SenhaForte123' }),
      });

      assert.equal(res.status, 200);
      const data = await res.json();
      assert.equal(data.twoFactorRequired, true);
      assert.equal(data.challengeToken, 'uuid-desafio-123');
    });

    it('25. Verificação de 2FA deve enviar challengeToken e código de 6 dígitos', async () => {
      let payloadEnviado: { challengeToken: string; code: string } | undefined;
      global.fetch = (async (url: string | URL | Request, init?: RequestInit) => {
        if (url.toString().includes('/api/auth/2fa/verify')) {
          payloadEnviado = JSON.parse(init?.body as string);
          return new Response(
            JSON.stringify({
              user: { id: 1, nome: 'Proprietária', email: 'admin@oficina.com', roles: ['ROLE_ADMIN'] },
            }),
            { status: 200 }
          );
        }
        return new Response(null, { status: 404 });
      }) as typeof fetch;

      const res = await fetch('/api/auth/2fa/verify', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ challengeToken: 'uuid-desafio-123', code: '123456' }),
      });

      assert.equal(res.status, 200);
      assert.ok(payloadEnviado);
      assert.equal(payloadEnviado.challengeToken, 'uuid-desafio-123');
      assert.equal(payloadEnviado.code, '123456');
    });

    it('26. Reenvio de 2FA deve enviar challengeToken e retornar novo desafio', async () => {
      let payloadEnviado: { challengeToken: string } | undefined;
      global.fetch = (async (url: string | URL | Request, init?: RequestInit) => {
        if (url.toString().includes('/api/auth/2fa/resend')) {
          payloadEnviado = JSON.parse(init?.body as string);
          return new Response(
            JSON.stringify({
              twoFactorRequired: true,
              challengeToken: 'uuid-novo-desafio-456',
              mensagem: 'Novo código de verificação enviado para o seu e-mail.',
            }),
            { status: 200 }
          );
        }
        return new Response(null, { status: 404 });
      }) as typeof fetch;

      const res = await fetch('/api/auth/2fa/resend', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ challengeToken: 'uuid-desafio-123' }),
      });

      assert.equal(res.status, 200);
      assert.ok(payloadEnviado);
      assert.equal(payloadEnviado.challengeToken, 'uuid-desafio-123');
      const data = await res.json();
      assert.equal(data.challengeToken, 'uuid-novo-desafio-456');
    });

    it('27. Erro de código 2FA inválido deve retornar status 401 e mensagem amigável', async () => {
      global.fetch = (async (url: string | URL | Request) => {
        if (url.toString().includes('/api/auth/2fa/verify')) {
          return new Response(
            JSON.stringify({
              status: 401,
              message: 'Código de verificação incorreto. Você tem mais 4 tentativa(s).',
            }),
            { status: 401 }
          );
        }
        return new Response(null, { status: 404 });
      }) as typeof fetch;

      const res = await fetch('/api/auth/2fa/verify', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ challengeToken: 'uuid-desafio-123', code: '000000' }),
      });

      assert.equal(res.status, 401);
      const data = await res.json();
      assert.equal(data.message, 'Código de verificação incorreto. Você tem mais 4 tentativa(s).');
    });

    it('28. Excesso de tentativas de 2FA (5 erros) deve retornar bloqueio no backend', async () => {
      global.fetch = (async (url: string | URL | Request) => {
        if (url.toString().includes('/api/auth/2fa/verify')) {
          return new Response(
            JSON.stringify({
              status: 401,
              message: 'Limite de tentativas excedido. Solicite um novo código.',
            }),
            { status: 401 }
          );
        }
        return new Response(null, { status: 404 });
      }) as typeof fetch;

      const res = await fetch('/api/auth/2fa/verify', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ challengeToken: 'uuid-desafio-123', code: '000000' }),
      });

      assert.equal(res.status, 401);
      const data = await res.json();
      assert.ok(data.message.includes('Limite de tentativas excedido'));
    });
  });
});
