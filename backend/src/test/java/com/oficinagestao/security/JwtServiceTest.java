package com.oficinagestao.security;

import com.nimbusds.jose.JWSAlgorithm;
import com.nimbusds.jose.JWSHeader;
import com.nimbusds.jose.crypto.MACSigner;
import com.nimbusds.jwt.JWTClaimsSet;
import com.nimbusds.jwt.SignedJWT;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.mock.env.MockEnvironment;

import static org.junit.jupiter.api.Assertions.*;

/**
 * Testes unitários para JwtService e validação de ambiente (ISSUE-004).
 */
class JwtServiceTest {

    @Test
    void generatedTokenHasBoundedAudienceAndNoDisplayName() {
        JwtService service = new JwtService("jwt-security-regression-secret-with-at-least-32-chars", 900000L);
        var usuario = new com.oficinagestao.entity.Usuario(
                "NOME PRIVADO SINTETICO", "jwt-security@example.invalid", "hash", true);
        org.springframework.test.util.ReflectionTestUtils.setField(usuario, "id", 19L);
        String token = service.generateToken(usuario);

        String[] parts = token.split("\\.");
        String header = new String(java.util.Base64.getUrlDecoder().decode(parts[0]), java.nio.charset.StandardCharsets.UTF_8);
        String payload = new String(java.util.Base64.getUrlDecoder().decode(parts[1]), java.nio.charset.StandardCharsets.UTF_8);
        assertTrue(header.contains("\"alg\":\"HS256\""));
        assertFalse(payload.contains("NOME PRIVADO SINTETICO"));
        assertFalse(payload.contains("\"nome\""));
        assertEquals(JwtService.ISSUER, service.extractClaims(token).getIssuer());
        assertTrue(service.extractClaims(token).getAudience().contains(JwtService.AUDIENCE));
    }

    @Test
    void rejectsSignedTokenWithoutExpectedIssuerAndAudience() throws Exception {
        String secret = "jwt-security-regression-secret-with-at-least-32-chars";
        JwtService service = new JwtService(secret, 900000L);
        byte[] digest = java.security.MessageDigest.getInstance("SHA-256")
                .digest(secret.getBytes(java.nio.charset.StandardCharsets.UTF_8));
        var unscoped = new SignedJWT(new JWSHeader(JWSAlgorithm.HS256), new JWTClaimsSet.Builder()
                .subject("jwt-security@example.invalid")
                .issueTime(new java.util.Date())
                .expirationTime(new java.util.Date(System.currentTimeMillis() + 900000L))
                .build());
        unscoped.sign(new MACSigner(digest));
        assertFalse(service.validateToken(unscoped.serialize()));
    }

    @Test
    void rejectsSignedTokenWithoutExpiration() throws Exception {
        String secret = "jwt-security-regression-secret-with-at-least-32-chars";
        JwtService service = new JwtService(secret, 900000L);
        byte[] digest = java.security.MessageDigest.getInstance("SHA-256")
                .digest(secret.getBytes(java.nio.charset.StandardCharsets.UTF_8));
        var noExpiry = new SignedJWT(new JWSHeader(JWSAlgorithm.HS256), new JWTClaimsSet.Builder()
                .subject("jwt-security@example.invalid")
                .issuer(JwtService.ISSUER)
                .audience(JwtService.AUDIENCE)
                .issueTime(new java.util.Date())
                .build());
        noExpiry.sign(new MACSigner(digest));
        assertFalse(service.validateToken(noExpiry.serialize()));
    }

    // =========================================================================
    // FASE 4.2.3: 8 CASOS DE TESTE OBRIGATÓRIOS DO JWT SECRET
    // =========================================================================

    @Test
    @DisplayName("Caso 1: Secret válido em ambiente de produção deve inicializar com sucesso")
    void caso1_secretValidoEmAmbienteValido_deveAceitar() {
        MockEnvironment env = new MockEnvironment();
        env.setActiveProfiles("prod");

        String secretForte = "chave-super-segura-gerada-aleatoriamente-2026-para-producao";

        JwtService service = assertDoesNotThrow(() ->
                new JwtService(secretForte, 900000L, env)
        );

        assertNotNull(service);
    }

    @Test
    @DisplayName("Caso 2: Secret ausente (null) em produção deve ser rejeitado com falha segura")
    void caso2_secretAusenteEmProducao_deveRejeitar() {
        MockEnvironment env = new MockEnvironment();
        env.setActiveProfiles("prod");

        IllegalStateException ex = assertThrows(IllegalStateException.class, () ->
                new JwtService(null, 900000L, env)
        );

        assertTrue(ex.getMessage().contains("JWT_SECRET é mandatória e não foi fornecida"));
        assertTrue(ex.getMessage().contains("CRITICAL SECURITY CONFIGURATION ERROR"));
    }

    @Test
    @DisplayName("Caso 3: Secret vazio ou em branco em produção deve ser rejeitado")
    void caso3_secretVazioEmProducao_deveRejeitar() {
        MockEnvironment env = new MockEnvironment();
        env.setActiveProfiles("production");

        assertThrows(IllegalStateException.class, () ->
                new JwtService("", 900000L, env)
        );

        assertThrows(IllegalStateException.class, () ->
                new JwtService("   ", 900000L, env)
        );
    }

    @Test
    @DisplayName("Caso 4: Secret inválido ou fraco (< 32 chars ou default) em produção deve ser rejeitado")
    void caso4_secretInvalidoOuFracoEmProducao_deveRejeitar() {
        MockEnvironment env = new MockEnvironment();
        env.setActiveProfiles("prod");

        // 4a. Secret com tamanho insuficiente (< 32 caracteres)
        IllegalStateException exCurto = assertThrows(IllegalStateException.class, () ->
                new JwtService("chave-curta-insegura-12345", 900000L, env)
        );
        assertTrue(exCurto.getMessage().contains("pelo menos 32 caracteres"));
        assertTrue(exCurto.getMessage().contains("no mínimo 32 caracteres"));

        // 4b. Secret padrão de desenvolvimento usado em produção
        IllegalStateException exPadrao = assertThrows(IllegalStateException.class, () ->
                new JwtService(JwtService.DEFAULT_DEV_SECRET, 900000L, env)
        );
        assertTrue(exPadrao.getMessage().contains("valor padrão de desenvolvimento é estritamente proibido"));
        assertTrue(exPadrao.getMessage().contains("O segredo JWT padrão de desenvolvimento foi detectado"));
    }

    @Test
    @DisplayName("Caso 5: Secret válido deve gerar JWT e validar o mesmo JWT com sucesso")
    void caso5_secretValido_gerarEValidarMesmoJwt_deveSerValido() {
        JwtService service = new JwtService("chave-secreta-de-testes-unificados-2026-com-tamanho-seguro", 900000L);
        com.oficinagestao.entity.Usuario usuario = new com.oficinagestao.entity.Usuario("RESPONSAVEL SINTETICO", "jwt-user@example.invalid", "hash", true);
        org.springframework.test.util.ReflectionTestUtils.setField(usuario, "id", 101L);
        usuario.addRole(new com.oficinagestao.entity.Role("ROLE_ADMIN", "Admin"));

        String token = service.generateToken(usuario);

        assertNotNull(token);
        assertTrue(service.validateToken(token));
        assertEquals("jwt-user@example.invalid", service.extractEmail(token));
        assertEquals(101L, service.extractUserId(token));
        assertTrue(service.extractRoles(token).contains("ROLE_ADMIN"));
        assertFalse(service.isTokenExpired(token));
    }

    @Test
    @DisplayName("Caso 6: JWT assinado com secret diferente deve ser considerado inválido")
    void caso6_jwtAssinadoComSecretDiferente_deveSerInvalido() {
        String secretA = "chave-secreta-do-servidor-A-com-mais-de-32-caracteres-ok";
        String secretB = "chave-secreta-do-servidor-B-com-mais-de-32-caracteres-ok";

        JwtService serviceA = new JwtService(secretA, 900000L);
        JwtService serviceB = new JwtService(secretB, 900000L);

        com.oficinagestao.entity.Usuario usuario = new com.oficinagestao.entity.Usuario("Usuario", "user@oficina.com", "hash", true);
        org.springframework.test.util.ReflectionTestUtils.setField(usuario, "id", 202L);

        String tokenDoServidorA = serviceA.generateToken(usuario);

        // Válido no serviço emissor
        assertTrue(serviceA.validateToken(tokenDoServidorA));

        // Rejeitado no serviço receptor com chave diferente
        assertFalse(serviceB.validateToken(tokenDoServidorA));
    }

    @Test
    @DisplayName("Caso 7: Secret inválido não deve ser exposto na mensagem de erro ou log")
    void caso7_secretInvalido_naoDeveSerExpostoEmMensagemDeErro() {
        MockEnvironment env = new MockEnvironment();
        env.setActiveProfiles("prod");

        String secretInvalidoFraco = "senha-fraca-secreta-123";

        IllegalStateException ex = assertThrows(IllegalStateException.class, () ->
                new JwtService(secretInvalidoFraco, 900000L, env)
        );

        // A mensagem de erro NUNCA deve expor o valor da chave secreta
        assertFalse(ex.getMessage().contains(secretInvalidoFraco),
                "VULNERABILIDADE: O valor do secret fornecido não pode ser vazado na mensagem de erro");
    }

    @Test
    @DisplayName("Caso 8: Em ambiente de desenvolvimento, deve permitir secret padrão com comodidade local")
    void caso8_desenvolvimento_devePermitirSecretPadrao() {
        MockEnvironment env = new MockEnvironment();
        env.setActiveProfiles("dev");

        assertDoesNotThrow(() ->
                new JwtService(JwtService.DEFAULT_DEV_SECRET, 900000L, env)
        );
    }

    // =========================================================================
    // CASOS ADICIONAIS FORENSES (SEC-01): VALIDAÇÕES SEM PROFILE E PRECEDÊNCIA
    // =========================================================================

    @Test
    @DisplayName("SEC-01: Profile ausente (sem profile) com DEFAULT_DEV_SECRET deve ser rejeitado (não permite uso silencioso)")
    void sec01_profileAusenteComDefaultSecret_deveRejeitar() {
        MockEnvironment envSemProfile = new MockEnvironment(); // Nenhum profile ativo

        IllegalStateException ex = assertThrows(IllegalStateException.class, () ->
                new JwtService(JwtService.DEFAULT_DEV_SECRET, 900000L, envSemProfile)
        );

        assertTrue(ex.getMessage().contains("O segredo JWT padrão de desenvolvimento foi detectado"));
        assertTrue(ex.getMessage().contains("estritamente proibido fora do ambiente explicitamente configurado como desenvolvimento"));
    }

    @Test
    @DisplayName("SEC-01: Profile ausente com secret ausente (null) deve falhar de forma segura")
    void sec01_profileAusenteComSecretAusente_deveRejeitar() {
        MockEnvironment envSemProfile = new MockEnvironment();

        IllegalStateException ex = assertThrows(IllegalStateException.class, () ->
                new JwtService(null, 900000L, envSemProfile)
        );

        assertTrue(ex.getMessage().contains("JWT_SECRET é mandatória e não foi fornecida"));
    }

    @Test
    @DisplayName("SEC-01: Profile ausente com secret vazio ou em branco deve falhar de forma segura")
    void sec01_profileAusenteComSecretVazioOuEspacos_deveRejeitar() {
        MockEnvironment envSemProfile = new MockEnvironment();

        assertThrows(IllegalStateException.class, () ->
                new JwtService("", 900000L, envSemProfile)
        );

        assertThrows(IllegalStateException.class, () ->
                new JwtService("     ", 900000L, envSemProfile)
        );
    }

    @Test
    @DisplayName("SEC-01: Profile ausente com secret menor que 32 caracteres deve ser rejeitado")
    void sec01_profileAusenteComSecretCurto_deveRejeitar() {
        MockEnvironment envSemProfile = new MockEnvironment();

        IllegalStateException ex = assertThrows(IllegalStateException.class, () ->
                new JwtService("chave-insegura-curta", 900000L, envSemProfile)
        );

        assertTrue(ex.getMessage().contains("mínimo 32 caracteres"));
    }

    @Test
    @DisplayName("SEC-01: Profile ausente com secret válido (>= 32 caracteres) deve inicializar com sucesso")
    void sec01_profileAusenteComSecretValido_deveAceitar() {
        MockEnvironment envSemProfile = new MockEnvironment();
        String secretValido = "uma-chave-secreta-totalmente-personalizada-de-producao-2026";

        JwtService service = assertDoesNotThrow(() ->
                new JwtService(secretValido, 900000L, envSemProfile)
        );

        assertNotNull(service);
    }

    @Test
    @DisplayName("SEC-01: Ambiente com profile dev mas com profile prod ativo conjuntamente deve priorizar prod e rejeitar default secret")
    void sec01_profileDevEProdConjuntamente_devePriorizarProdERejeitarDefaultSecret() {
        MockEnvironment env = new MockEnvironment();
        env.setActiveProfiles("dev", "prod");

        IllegalStateException ex = assertThrows(IllegalStateException.class, () ->
                new JwtService(JwtService.DEFAULT_DEV_SECRET, 900000L, env)
        );

        assertTrue(ex.getMessage().contains("O segredo JWT padrão de desenvolvimento foi detectado"));
    }
}
