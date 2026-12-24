package com.oficinagestao.security;

import com.oficinagestao.entity.Role;
import com.oficinagestao.entity.Usuario;
import com.nimbusds.jose.JOSEException;
import com.nimbusds.jose.JWSAlgorithm;
import com.nimbusds.jose.JWSHeader;
import com.nimbusds.jose.crypto.MACSigner;
import com.nimbusds.jose.crypto.MACVerifier;
import com.nimbusds.jwt.JWTClaimsSet;
import com.nimbusds.jwt.SignedJWT;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.env.Environment;
import org.springframework.core.env.Profiles;
import org.springframework.stereotype.Service;

import javax.crypto.SecretKey;
import javax.crypto.spec.SecretKeySpec;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.text.ParseException;
import java.util.Date;
import java.util.List;
import java.util.Set;
import java.util.stream.Collectors;

@Service
public class JwtService {

    public static final String DEFAULT_DEV_SECRET = "default-secret-key-oficina-gestao-dev-environment-2026-secure-token";
    public static final int MIN_SECRET_LENGTH = 32;
    public static final String ISSUER = "oficina-gestao";
    public static final String AUDIENCE = "oficina-gestao-api";

    private final SecretKey secretKey;
    private final long expirationMs;

    @Autowired
    public JwtService(
            @Value("${security.jwt.secret}") String secret,
            @Value("${security.jwt.expiration-ms:900000}") long expirationMs,
            Environment environment
    ) {
        validarSecretParaAmbiente(secret, environment);
        this.secretKey = deriveKey(secret);
        this.expirationMs = expirationMs;
    }

    // Construtor de conveniência para testes unitários isolados
    public JwtService(String secret, long expirationMs) {
        this(secret, expirationMs, null);
    }

    public static boolean isProductionEnvironment(Environment environment) {
        if (environment != null && environment.acceptsProfiles(Profiles.of("prod", "production"))) {
            return true;
        }
        String envVar = System.getenv("ENVIRONMENT");
        return "prod".equalsIgnoreCase(envVar)
                || "production".equalsIgnoreCase(envVar)
                || Boolean.parseBoolean(System.getenv("RENDER"))
                || System.getenv("RAILWAY_ENVIRONMENT") != null;
    }

    public static boolean isDevEnvironment(Environment environment) {
        if (environment == null) {
            return false;
        }
        if (isProductionEnvironment(environment)) {
            return false;
        }
        return environment.acceptsProfiles(Profiles.of("dev", "test"));
    }

    public static void validarSecretParaAmbiente(String secret, Environment environment) {
        if (secret == null || secret.isBlank()) {
            throw new IllegalStateException("FALHA DE INICIALIZAÇÃO (CRITICAL SECURITY CONFIGURATION ERROR): A variável de ambiente JWT_SECRET é mandatória e não foi fornecida.");
        }

        if (secret.trim().length() < MIN_SECRET_LENGTH) {
            throw new IllegalStateException("FALHA DE SEGURANÇA (CRITICAL SECURITY CONFIGURATION ERROR): A chave JWT_SECRET deve possuir no mínimo 32 caracteres (pelo menos 32 caracteres / 256 bits) para conformidade com HMAC-SHA256.");
        }

        if (DEFAULT_DEV_SECRET.equals(secret.trim())) {
            if (!isDevEnvironment(environment)) {
                throw new IllegalStateException("FALHA DE SEGURANÇA (CRITICAL SECURITY CONFIGURATION ERROR): O segredo JWT padrão de desenvolvimento foi detectado. O valor padrão de desenvolvimento é estritamente proibido fora do ambiente explicitamente configurado como desenvolvimento ('dev'). Forneça uma chave secreta exclusiva via variável de ambiente JWT_SECRET.");
            }
        }
    }

    private SecretKey deriveKey(String secret) {
        try {
            // Garante uma chave segura de 256 bits via SHA-256
            MessageDigest sha256 = MessageDigest.getInstance("SHA-256");
            byte[] hash = sha256.digest(secret.getBytes(StandardCharsets.UTF_8));
            return new SecretKeySpec(hash, "HmacSHA256");
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException("Algoritmo SHA-256 não disponível", e);
        }
    }

    public String generateToken(Usuario usuario) {
        int tokenVersion = usuario.getTokenVersion() != null ? usuario.getTokenVersion() : 0;
        return generateToken(usuario, tokenVersion);
    }

    public String generateToken(Usuario usuario, int tokenVersion) {
        Date now = new Date();
        Date expiryDate = new Date(now.getTime() + expirationMs);

        List<String> roles = usuario.getRoles().stream()
                .map(Role::getNome)
                .collect(Collectors.toList());

        var claims = new JWTClaimsSet.Builder()
                .subject(usuario.getEmail())
                .issuer(ISSUER)
                .audience(List.of(AUDIENCE))
                .claim("userId", usuario.getId())
                .claim("roles", roles)
                .claim("tokenVersion", tokenVersion)
                .issueTime(now)
                .expirationTime(expiryDate)
                .build();
        var jwt = new SignedJWT(new JWSHeader(JWSAlgorithm.HS256), claims);
        try {
            jwt.sign(new MACSigner(secretKey));
            return jwt.serialize();
        } catch (JOSEException e) {
            throw new IllegalStateException("Falha ao assinar JWT", e);
        }
    }

    public boolean validateToken(String token) {
        try {
            extractClaims(token);
            return true;
        } catch (IllegalArgumentException e) {
            return false;
        }
    }

    public String extractEmail(String token) {
        return extractClaims(token).getSubject();
    }

    public Long extractUserId(String token) {
        Object userId = extractClaims(token).getClaim("userId");
        if (userId instanceof Number number) {
            return number.longValue();
        }
        return null;
    }

    public Integer extractTokenVersion(String token) {
        try {
            Object version = extractClaims(token).getClaim("tokenVersion");
            if (version instanceof Number number) {
                return number.intValue();
            }
            return null;
        } catch (IllegalArgumentException e) {
            return null;
        }
    }

    public Set<String> extractRoles(String token) {
        try {
            List<String> roles = extractClaims(token).getStringListClaim("roles");
            return roles != null ? Set.copyOf(roles) : Set.of();
        } catch (ParseException e) {
            throw new IllegalArgumentException("Roles do JWT invalidos");
        }
    }

    JWTClaimsSet extractClaims(String token) {
        // Accept only compact signed tokens. Reject JWE before handing any data to Nimbus.
        if (token == null || token.split("\\.", 4).length != 3) {
            throw new IllegalArgumentException("Formato de JWT invalido");
        }
        try {
            SignedJWT jwt = SignedJWT.parse(token);
            JWSHeader header = jwt.getHeader();
            if (!JWSAlgorithm.HS256.equals(header.getAlgorithm())
                    || !header.isBase64URLEncodePayload()
                    || header.toJSONObject().containsKey("zip")
                    || !jwt.verify(new MACVerifier(secretKey))) {
                throw new IllegalArgumentException("Cabecalho ou assinatura JWT invalida");
            }

            JWTClaimsSet claims = jwt.getJWTClaimsSet();
            Date now = new Date();
            Date expiration = claims.getExpirationTime();
            Date notBefore = claims.getNotBeforeTime();
            if (!ISSUER.equals(claims.getIssuer()) || !claims.getAudience().contains(AUDIENCE)
                    || expiration == null || claims.getIssueTime() == null
                    || claims.getIssueTime().after(now) || (notBefore != null && notBefore.after(now))) {
                throw new IllegalArgumentException("JWT fora da politica de validade");
            }
            if (!expiration.after(now)) {
                throw new ExpiredTokenException();
            }
            return claims;
        } catch (ParseException | JOSEException e) {
            // Parsing errors from a library can include parts of the untrusted token.
            throw new IllegalArgumentException("JWT invalido");
        }
    }

    public boolean isTokenExpired(String token) {
        try {
            extractClaims(token);
            return false;
        } catch (ExpiredTokenException e) {
            return true;
        } catch (IllegalArgumentException e) {
            return false;
        }
    }

    public long getExpirationMs() {
        return expirationMs;
    }

    private static final class ExpiredTokenException extends IllegalArgumentException {
        private ExpiredTokenException() {
            super("JWT expirado");
        }
    }
}
