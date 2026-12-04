# Preparação para homologação Google Cloud Run

**Estado:** implementação local candidata; nenhum deploy realizado. Produção NO-GO. Use este documento com o [roteiro de homologação de segurança](security-hardening/homologacao.md) e o [registro da release](release-pre-homologacao/README.md).

**Domínio oficial futuro:** `oficinabrunosoldas.com.br`. O domínio `oficinagestao.com.br` citado em documentos históricos estava incorreto e não pertence ao projeto. A delegação no Registro.br para Cloudflare Free está em transição; nenhum DNS ou serviço cloud foi alterado nesta etapa. Durante a homologação isolada, use a URL nativa HTTPS do Cloud Run e configure CORS para essa origem exata. Não antecipe cookies compartilhados entre subdomínios nem roteie tráfego público para o domínio oficial antes da aprovação de go-live.

**Planejamento administrativo informado pelo proprietário:** o projeto Google Cloud principal é `oficina-gestao-516023`. O projeto `oficinagestao-homologacao` foi excluído; homologação e produção são planejadas no projeto principal com recursos, identidades, permissões e credenciais segregados. Há orçamento configurado de R$ 20 mensais, sem garantia de custo zero. O proprietário escolheu o projeto Neon `Oficina`, branch `production`, plano Free, como destino definitivo de produção. Essa branch não é destino de testes. Nenhum desses recursos foi acessado ou alterado nesta etapa.

## Migrations e conta inicial (candidatos locais)

O processo separado `backend/Dockerfile.migrations` contém as 25 migrations originais. Ele aceita apenas `info`, `validate` e `migrate`, com credenciais fornecidas separadamente e URL PostgreSQL com `sslmode=verify-full` fora dos testes sintéticos. A única opção adicional aceita na URL é `sslfactory=org.postgresql.ssl.DefaultJavaSSLFactory`, que usa a cadeia de confiança Java; opções de factory, hostname ou CA alternativas são recusadas. Execute `migrate` como job administrativo isolado antes do backend; valide o digest auditado, o histórico e o backup do banco de homologação antes da operação. Não execute migrations pelo backend. O perfil `prod,cloud` valida o histórico Flyway e o schema Hibernate no startup; um banco vazio, incompleto ou incompatível deve impedir o início do servidor. Não utilizar esse procedimento em Neon operacional sem aprovação própria.

O perfil cloud desativa o bootstrap automático por `INITIAL_ADMIN_*`. Uma primeira conta deve ser provisionada por processo administrativo efêmero, chamando `com.oficinagestao.config.AdminProvisionMain` com `ADMIN_PROVISION_REQUESTED=true`, `DB_URL`, `DB_USERNAME`, `DB_PASSWORD`, `INITIAL_ADMIN_NAME`, `INITIAL_ADMIN_EMAIL` e `INITIAL_ADMIN_PASSWORD` em ambiente privado de homologação. O comando exige TLS `verify-full`, valida a política de senha e usa BCrypt e transação. Execute apenas após a B24, com autorização específica e verificação do destino. Remova as credenciais temporárias do ambiente de execução ao concluir. Não exponha a conta ou senha em logs.

## Saúde do backend (preparação local)

`GET /internal/health/live` indica apenas que o processo Spring está atendendo requisições: retorna HTTP 200 com `{"status":"UP"}` e `Cache-Control: no-store`, sem consultar PostgreSQL, Flyway ou SMTP. Essa é a rota candidata a uma futura probe de liveness do Cloud Run; nenhuma probe cloud está configurada nesta etapa. A rota permite somente GET anônimo e não expõe detalhes do ambiente.

`GET /api/health` continua sendo o diagnóstico de disponibilidade funcional: consulta o banco, conserva o cache de três segundos e retorna 503 quando a conexão falha. O `HEALTHCHECK` da imagem Docker permanece nessa rota, pois o Docker Compose exige backend funcional antes de iniciar frontend e Nginx. Assim, durante uma indisponibilidade transitória do banco, o processo pode permanecer vivo enquanto o diagnóstico funcional indica falha.

O startup ainda inclui Flyway e validação Hibernate antes de a aplicação aceitar requisições. Uma estratégia separada de readiness e de execução de migrations depende das próximas etapas de arquitetura; não se deve usar liveness como prova de disponibilidade do banco. A periodicidade de probes na nuvem deverá considerar o consumo de conexões e a suspensão do Neon Free.

## Arquitetura atual

O monorepo produz duas imagens de serviço e uma imagem separada para migrations. O serviço **frontend** (Next.js 16, Node 22, porta 3000) pode ser público em HTTPS. O serviço **backend** (Spring Boot 4, Java 21, porta 8080) deve exigir IAM; conceda `roles/run.invoker` apenas à identidade de execução do frontend. O navegador chama `/api/*` na origem do frontend. O route handler Next obtém um ID token do metadata server com audience da URL do backend e o envia em `X-Serverless-Authorization`. O JWT da aplicação, cookies, CSRF e streaming PDF/CSV passam separadamente. O navegador não recebe o token IAM nem acessa o Neon diretamente.

Durante a homologação, o backend usa PostgreSQL descartável ou ambiente temporário isolado, sem conexão com a branch Neon `production`. A URL JDBC deve usar `sslmode=verify-full` com CA confiável e hostname validado. O 2FA exige SMTP de homologação. Segredos devem existir como referências separadas no Secret Manager: `JWT_SECRET`, `RATE_LIMIT_SECRET`, `SERVICE_PROXY_SECRET`, `DB_PASSWORD` e `MAIL_PASSWORD`.

## Preparação do destino definitivo Neon

O projeto `Oficina` e a branch `production` são o destino definitivo escolhido pelo proprietário. Essa escolha não autoriza conexão, migration, limpeza ou deploy. Antes de qualquer operação no banco, obter autorização específica para um inventário somente leitura, identificar registros estruturais e registros comprovadamente sintéticos, produzir backup privado consistente e validar a restauração em destino isolado. Ensaiar a compatibilidade das migrations e da aplicação no destino temporário. Planejar a implantação inicial com acesso restrito, preservar migrations, parâmetros, cadastros estruturais, permissões e o administrador autorizado. Qualquer limpeza deve ser transacional, limitada aos registros comprovadamente sintéticos, com prévia autorização específica e recuperação testada. Rotacionar credenciais operacionais quando necessário. Liberar acesso público somente após confirmar a integridade do destino e a limpeza aprovada.

## Antes de publicar uma revisão de homologação

1. Confirmar os quatro workflows verdes no SHA exato aprovado; conferir V1–V24 preservadas, a baseline neutra B24 para bancos novos e `clean verify`. Seguir a [remediação e publicação por digest](homologacao-gcp-20261104/remediacao.md); não aplicar os seeds históricos V11/V12 em um banco novo de homologação.
2. Criar projeto, faturamento, orçamento e alertas; limitar instâncias e conexões PostgreSQL de acordo com a capacidade medida. Alertas não interrompem cobrança.
3. Usar PostgreSQL descartável ou ambiente temporário isolado e SMTP de homologação. Planejar backup, restauração e rollback nesse ambiente; não conectar à branch de produção.
4. Definir identidade do frontend com `roles/run.invoker` no backend. Testar negação de invocação anônima e por identidade sem permissão. Não tornar o backend público para contornar um 401.
5. Distribuir variáveis conforme [.env.homolog.example](../.env.homolog.example). O backend recebe DB, JWT, rate limiter e SMTP; o frontend recebe apenas `INTERNAL_BACKEND_URL`, `SERVICE_PROXY_SECRET` e `TRUSTED_PROXY_HOPS` depois de medir a cadeia real do ingresso.
6. Validar TLS/hostname Neon, STARTTLS/identidade SMTP, cookies Secure, CORS exato, CSP nonce, proxy, CSRF, 2FA, PWA, PDF/CSV, estoque/OS, rate limiting entre réplicas e observabilidade.
7. Ensaiar rotação coordenada dos três segredos. Para `RATE_LIMIT_SECRET`, drenar escritores antigos e aguardar a maior janela ativa antes da troca; a V24 impede que gerações divergentes dividam o orçamento.

Os scripts em `scripts/homologation/` auxiliam as verificações. Resultados locais com certificados efêmeros não aprovam IAM, ingresso, Neon ou SMTP reais. O deploy e a homologação efetiva são tarefas separadas.

Nginx, Docker Compose, backup off-site e o workflow Oracle permanecem no repositório como infraestrutura legada/contingência e validação de scripts; não fazem parte dos dois serviços Cloud Run.
