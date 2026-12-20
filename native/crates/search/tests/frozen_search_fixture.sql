INSERT INTO questions(id,display_order,content,answer_markdown,review,source,tags) VALUES
  (100,1,'目标题','','','',''),
  (200,3,'真正文本 2348 和 #1 和 #999','','','',''),
  (300,2,'题干 ![可见说明](/static/uploads/body2348.png)','','','',''),
  (400,4,'普通题','![解析说明](/static/uploads/answer2348.png)',
   '<img srcset=''/static/uploads/review2348.png 2x'' alt=''评析说明''>','',''),
  (500,5,'字面 100%_ 和 $x_{2}=3$','','','来源记录','分类标签'),
  (710,7,'等比数列','求通项公式','','课堂 练习',''),
  (720,8,'等差数列','求通项','','课堂 练习',''),
  (730,9,'通项与等比中项','','','课堂 练习',''),
  (740,10,'等比数列','求前五项和','','课堂 练习','');
WITH RECURSIVE tokens(n) AS (SELECT 0 UNION ALL SELECT n+1 FROM tokens WHERE n<119)
INSERT INTO questions(id,display_order,content,tags)
SELECT 600,6,group_concat(printf('Term%04d',n),' ')||' ![](/static/uploads/hidden.png)','100%_'
FROM tokens;
INSERT INTO knowledge_points(code,name,original_name,source) VALUES
  ('kp-main','主测试点','主测试点','synthetic'),
  ('kP_aux','辅测试点','辅测试点','synthetic');
INSERT INTO question_knowledge_points(question_id,point_code,role,status,position) VALUES
  (100,'kp-main','main','confirmed',0),
  (200,'kp-main','auxiliary','confirmed',0),
  (200,'kP_aux','main','suggested',1),
  (300,'kp-main','main','suggested',0),
  (400,'kp-main','main','confirmed',0),
  (400,'kP_aux','auxiliary','confirmed',1),
  (500,'kP_aux','auxiliary','confirmed',0),
  (710,'kp-main','main','confirmed',0),
  (730,'kp-main','auxiliary','suggested',0);
