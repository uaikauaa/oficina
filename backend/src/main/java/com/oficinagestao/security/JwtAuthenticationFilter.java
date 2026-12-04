package com.oficinagestao.security;

import com.oficinagestao.repository.UsuarioRepository;
import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.Cookie;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.security.web.authentication.WebAuthenticationDetailsSource;
import org.springframework.http.HttpMethod;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;
import org.springframework.web.util.ServletRequestPathUtils;
import org.springframework.web.util.pattern.PathPattern;
import org.springframework.web.util.pattern.PathPatternParser;

import java.io.IOException;
import java.util.List;
import java.util.Optional;
import java.util.Set;
import java.util.stream.Collectors;

@Component
public class JwtAuthenticationFilter extends OncePerRequestFilter {
    private static final PathPattern LIVENESS_PATH =
            PathPatternParser.defaultInstance.parse("/internal/health/live");

    private final JwtService jwtService;
    private final UsuarioRepository usuarioRepository;

    public JwtAuthenticationFilter(JwtService jwtService, UsuarioRepository usuarioRepository) {
        this.jwtService = jwtService;
        this.usuarioRepository = usuarioRepository;
    }

    @Override
    protected boolean shouldNotFilter(HttpServletRequest request) {
        if (!HttpMethod.GET.matches(request.getMethod())) return false;
        try {
            return LIVENESS_PATH.matches(ServletRequestPathUtils.parse(request).pathWithinApplication());
        } catch (IllegalArgumentException malformedPath) {
            return false;
        }
    }

    @Override
    protected void doFilterInternal(
            HttpServletRequest request,
            HttpServletResponse response,
            FilterChain filterChain
    ) throws ServletException, IOException {

        String token = resolveToken(request);

        if (token != null && jwtService.validateToken(token)) {
            String email = jwtService.extractEmail(token);
            Long userId = jwtService.extractUserId(token);
            Set<String> roles = jwtService.extractRoles(token);
            Integer tokenVersion = jwtService.extractTokenVersion(token);

            if (email != null && SecurityContextHolder.getContext().getAuthentication() == null) {
                if (isTokenVersionValida(userId, email, tokenVersion)) {
                    List<SimpleGrantedAuthority> authorities = roles.stream()
                            .map(SimpleGrantedAuthority::new)
                            .collect(Collectors.toList());

                    AuthenticatedUser principal = new AuthenticatedUser(userId, email);
                    UsernamePasswordAuthenticationToken authentication =
                            new UsernamePasswordAuthenticationToken(principal, null, authorities);
                    authentication.setDetails(new WebAuthenticationDetailsSource().buildDetails(request));

                    SecurityContextHolder.getContext().setAuthentication(authentication);
                }
            }
        }

        filterChain.doFilter(request, response);
    }

    private boolean isTokenVersionValida(Long userId, String email, Integer tokenVersionInJwt) {
        if (tokenVersionInJwt == null) {
            return false;
        }

        if (userId != null) {
            Optional<Integer> currentVersion = usuarioRepository.findActiveTokenVersionById(userId);
            return currentVersion.isPresent() && currentVersion.get().equals(tokenVersionInJwt);
        }

        if (email != null && !email.isBlank()) {
            Optional<Integer> currentVersion = usuarioRepository.findActiveTokenVersionByEmail(email);
            return currentVersion.isPresent() && currentVersion.get().equals(tokenVersionInJwt);
        }

        return false;
    }

    private String resolveToken(HttpServletRequest request) {
        // 1. Tenta extrair do Header Authorization: Bearer <token>
        String bearerToken = request.getHeader("Authorization");
        if (bearerToken != null && bearerToken.startsWith("Bearer ")) {
            return bearerToken.substring(7);
        }

        // 2. Tenta extrair do Cookie HttpOnly "access_token"
        if (request.getCookies() != null) {
            for (Cookie cookie : request.getCookies()) {
                if ("access_token".equals(cookie.getName()) && cookie.getValue() != null && !cookie.getValue().isBlank()) {
                    return cookie.getValue();
                }
            }
        }

        return null;
    }
}
