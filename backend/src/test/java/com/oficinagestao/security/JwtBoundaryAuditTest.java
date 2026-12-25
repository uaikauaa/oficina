package com.oficinagestao.security;

import org.junit.jupiter.api.Test;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.time.Instant;
import java.util.Base64;
import java.util.Set;

import static org.junit.jupiter.api.Assertions.*;

class JwtBoundaryAuditTest {
    private static final String SECRET = "independent-jwt-boundary-audit-synthetic-key-2026";
    private static final String HS256 = "{\"alg\":\"HS256\"}";
    private final JwtService service = new JwtService(SECRET, 900000L);

    @Test
    void acceptsExistingCompactTokensWithSameKeyAndRejectsThemAfterKeyReplacement() throws Exception {
        long now = Instant.now().getEpochSecond();
        String claims = claims(now - 1, now + 60);
        String token = sign(HS256, claims, "HmacSHA256");
        assertTrue(service.validateToken(token));
        assertEquals("audit@oficina.invalid", service.extractEmail(token));
        assertEquals(42L, service.extractUserId(token));
        assertEquals(7, service.extractTokenVersion(token));
        assertEquals(Set.of("ROLE_ADMIN"), service.extractRoles(token));
        assertTrue(service.validateToken(sign(HS256,
                claims.replace("[\"oficina-gestao-api\"]", "\"oficina-gestao-api\""), "HmacSHA256")));

        var restarted = new JwtService(SECRET, 900000L);
        var rotated = new JwtService("different-synthetic-signing-key-after-rotation", 900000L);
        assertTrue(restarted.validateToken(token));
        assertFalse(rotated.validateToken(token));
        assertFalse(rotated.isTokenExpired(token));
    }

    @Test
    void rejectsInvalidSignaturesAlgorithmsAndClaims() throws Exception {
        long now = Instant.now().getEpochSecond();
        String valid = claims(now - 1, now + 60);
        String[] parts = sign(HS256, valid, "HmacSHA256").split("\\.");
        assertFalse(service.validateToken(parts[0] + "." + base64(valid.replace("audit@", "other@")) + "." + parts[2]));
        assertFalse(service.validateToken(base64("{\"alg\":\"none\"}") + "." + parts[1] + "."));
        assertFalse(service.validateToken(sign("{\"alg\":\"HS512\"}", valid, "HmacSHA512")));
        assertFalse(service.validateToken(sign(HS256, valid.replace("\"oficina-gestao\"", "\"other\""), "HmacSHA256")));
        assertFalse(service.validateToken(sign(HS256, valid.replace("oficina-gestao-api", "other-api"), "HmacSHA256")));
        assertFalse(service.validateToken(sign(HS256, claims(now + 60, now + 90), "HmacSHA256")));
        assertFalse(service.validateToken(sign(HS256, valid.replaceFirst("\\{", "{\"nbf\":" + (now + 60) + ","), "HmacSHA256")));
        String expired = sign(HS256, claims(now - 60, now - 1), "HmacSHA256");
        assertFalse(service.validateToken(expired));
        assertTrue(service.isTokenExpired(expired));
    }

    @Test
    void rejectsJweCompressionAndMalformedInput() throws Exception {
        String jwe = base64("{\"alg\":\"dir\",\"enc\":\"A256GCM\",\"zip\":\"DEF\"}") + "..a.b.c";
        assertFalse(service.validateToken(jwe));
        assertFalse(service.validateToken(sign("{\"alg\":\"HS256\",\"zip\":\"DEF\"}", "not-compressed", "HmacSHA256")));
        assertFalse(service.validateToken(sign(HS256, "not-json", "HmacSHA256")));
        assertFalse(service.validateToken("invalid.payload.signature"));
        assertFalse(service.validateToken("only-one-segment"));
        assertFalse(service.validateToken(null));
    }

    private static String claims(long issued, long expires) {
        return """
                {"sub":"audit@oficina.invalid","iss":"oficina-gestao","aud":["oficina-gestao-api"],
                 "iat":%d,"exp":%d,"userId":42,"roles":["ROLE_ADMIN"],"tokenVersion":7}
                """.formatted(issued, expires);
    }

    private static String sign(String header, String payload, String algorithm) throws GeneralSecurityException {
        String hash = algorithm.equals("HmacSHA512") ? "SHA-512" : "SHA-256";
        var key = MessageDigest.getInstance(hash).digest(SECRET.getBytes(StandardCharsets.UTF_8));
        var mac = Mac.getInstance(algorithm);
        mac.init(new SecretKeySpec(key, algorithm));
        String input = base64(header) + "." + base64(payload);
        byte[] signature = mac.doFinal(input.getBytes(StandardCharsets.US_ASCII));
        return input + "." + Base64.getUrlEncoder().withoutPadding().encodeToString(signature);
    }

    private static String base64(String text) {
        return Base64.getUrlEncoder().withoutPadding().encodeToString(text.getBytes(StandardCharsets.UTF_8));
    }
}
