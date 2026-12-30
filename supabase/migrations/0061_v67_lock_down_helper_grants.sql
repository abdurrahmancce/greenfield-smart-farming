-- v67: close an execute-permission gap found in the post-launch review.
-- Functions that were dropped and re-created in 0058/0059 got the default grant
-- (public + anon). They already refuse non-staff callers, but an anonymous caller
-- could still reach admin_deals(), which runs the stale-deal sweep first.
-- Revoke the default and grant only to signed-in users.

revoke all on function public.admin_deals(boolean) from public, anon;
grant execute on function public.admin_deals(boolean) to authenticated;

revoke all on function public.is_senior_plus() from public, anon;
grant execute on function public.is_senior_plus() to authenticated;

revoke all on function public.staff_tier(text, boolean) from public, anon;
grant execute on function public.staff_tier(text, boolean) to authenticated;

revoke all on function public.staff_label(text, boolean) from public, anon;
grant execute on function public.staff_label(text, boolean) to authenticated;
